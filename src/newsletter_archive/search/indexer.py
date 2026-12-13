"""``archive index``: build and update the search store from the archived post JSON.

start → load → clean → fingerprint → plan (guards, spending ceiling, dry run) → for each post:
chunk + summarise + embed + write (one transaction) → remove → verify → report.

The first run builds generation 1 (status ``building``) and activates it once verified; later
runs update the active generation in place. A different embedding model or dimension needs a
new generation (``--refresh``, see ``generations.py``). Failures are per post: they are
recorded and retried next run, and never stop the other posts.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import psycopg
from pgvector import HalfVector
from psycopg import sql

from ..config import Config, is_local_model
from ..errors import ArchiveError
from ..schema import validate_post
from ..store import load_manifest
from . import db
from .boilerplate import LOSS_WARN_FRACTION, Boilerplate, merge_boilerplate
from .chunking import Chunk, heading_line
from .embeddings import (
    CachedEmbedder,
    EmbeddingCache,
    EmbeddingInputError,
    EmbeddingResponseError,
    check_input,
    input_format,
    text_key,
    verify_weights,
)
from .fingerprint import post_fingerprint
from .gemini import CircuitOpenError, GeminiAuthError, GeminiError
from .models import Post
from .planner import (
    MAX_ATTEMPTS,
    SUMMARY_EMBED_TOKENS,
    SUMMARY_STAGE,
    Estimate,
    Failure,
    Plan,
    Prepared,
    Stored,
    make_plan,
)
from .prepare import boilerplate_by_source, fit_path, matching_sections, split_passages
from .summaries import (
    CachedSummarizer,
    SummaryCache,
    SummaryError,
    summary_key,
)
from .text import fold

log = logging.getLogger("newsletter_archive.search.indexer")

ELIGIBLE = ("ok", "partial")
STUCK_AFTER_RUNS = 2
# Failures no index version can fix (bad JSON, no text left): they never block a build or a swap.
PERMANENT_STAGES = ("load", "chunk")
PostCallback = Callable[[str, str, str, str | None], None]


def _no_callback(slug: str, stage: str, status: str, detail: str | None = None) -> None:
    return None


class IndexError_(ArchiveError):
    """An index run can't go ahead (exit 1)."""


class ModelChangedError(IndexError_):
    def __init__(self, active: db.Generation, model: str, dim: int) -> None:
        super().__init__(
            f"The search store was built with {active.embedding_model} ({active.embedding_dim} dimensions) "
            f"but the config asks for {model} ({dim}); a new index version is needed: "
            "run `archive index --refresh`"
            + (
                " (put the model folder in place first, see README: The embedding model; "
                "`--refresh --no-swap` then `--swap` checks quality before switching). "
                f"To keep {active.embedding_model} instead, set search.embedding_model: "
                f"{active.embedding_model} in config.yaml"
                if is_local_model(model) and not is_local_model(active.embedding_model)
                else ""
            )
        )


class SpendingCeilingError(IndexError_):
    pass


class VerifyError(IndexError_):
    pass


@dataclass
class IndexOptions:
    limit: int | None = None
    dry_run: bool = False
    retry_failed: bool = False
    allow_mass_delete: bool = False
    yes: bool = False
    # index versions (generations.py)
    refresh: bool = False  # build a new generation with the configured model
    no_swap: bool = False  # with refresh: build it but don't make it live
    swap: bool = False  # make the newest ready generation live
    rollback: bool = False  # make the previous generation live again
    force: bool = False  # swap even if the quality gate says the new one is worse


@dataclass
class IndexReport:
    generation: int = 0
    mode: str = "incremental"
    indexed: list[str] = field(default_factory=list)
    unchanged: int = 0
    removed: list[str] = field(default_factory=list)
    guarded: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)  # post id -> "stage: error"
    summaries_failed: dict[str, str] = field(default_factory=dict)
    boilerplate_paragraphs: int = 0
    heavy_loss: list[str] = field(default_factory=list)
    sections_skipped: int = 0  # under a heading in search.skip_headings
    no_parents: int = 0  # posts whose file has no parent headings yet, with heading_path on
    all_skipped: list[str] = field(default_factory=list)  # every section matched: indexed in full
    passages: int = 0
    summaries: int = 0
    embedded: int = 0
    cache_hits: int = 0
    tokens_sent: int = 0
    estimate: Estimate | None = None
    unindexed: list[tuple[str, str | None]] = field(default_factory=list)  # (post id, fetched_at)
    stuck: list[str] = field(default_factory=list)
    not_attempted: list[str] = field(default_factory=list)  # breaker open: nothing was sent
    breaker_open: bool = False
    build_incomplete: bool = False
    limited: bool = False  # --limit left eligible posts out of this run
    notes: list[str] = field(default_factory=list)  # e.g. from a swap or rollback
    elapsed_seconds: float = 0.0
    status: str = "ok"

    def counts(self) -> dict[str, Any]:
        return {
            "indexed": len(self.indexed),
            "unchanged": self.unchanged,
            "removed": len(self.removed),
            "guarded": len(self.guarded),
            "skipped": len(self.skipped),
            "failed": len(self.failed),
            "summaries_failed": len(self.summaries_failed),
            "not_attempted": len(self.not_attempted),
            "passages": self.passages,
            "summaries": self.summaries,
            "embedded": self.embedded,
            "cache_hits": self.cache_hits,
            "tokens_sent": self.tokens_sent,
        }

    def lines(self) -> list[str]:
        out = [
            f"Index summary (generation {self.generation}, {self.mode}): indexed={len(self.indexed)} "
            f"unchanged={self.unchanged} removed={len(self.removed)} failed={len(self.failed)} "
            f"skipped={len(self.skipped)} passages={self.passages} summaries={self.summaries}",
            f"Embeddings: inputs embedded={self.embedded} cache hits={self.cache_hits} "
            f"tokens sent={self.tokens_sent:,}; boilerplate paragraphs removed={self.boilerplate_paragraphs}",
        ]
        if self.estimate:
            out.append(f"Estimate: {self.estimate.line()}")
        if self.guarded:
            out.append(
                f"Deletion guard stopped {len(self.guarded)} removals "
                "(pass --allow-mass-delete if intended): "
                + ", ".join(self.guarded[:10])
                + (" …" if len(self.guarded) > 10 else "")
            )
        for post_id, problem in sorted(self.failed.items()):
            out.append(f"Failed: {post_id}: {problem}")
        for post_id, problem in sorted(self.summaries_failed.items()):
            out.append(f"Summary missing: {post_id}: {problem}")
        for post_id in self.heavy_loss:
            out.append(f"Warning: boilerplate filter removed over 20% of {post_id}")
        if self.sections_skipped:
            out.append(f"Sections left out by search.skip_headings: {self.sections_skipped}")
        if self.no_parents:
            out.append(
                f"{self.no_parents} posts have no parent headings yet, so search.heading_path has only "
                "their own headings to use; run `archive extract`, then index again"
            )
        for post_id in self.all_skipped:
            out.append(
                f"Warning: every section of {post_id} is on search.skip_headings; it is indexed in full"
            )
        for post_id, fetched in self.unindexed:
            out.append(f"Not indexed yet: {post_id} (fetched {utc_age(fetched)})")
        if self.not_attempted:
            out.append(
                f"Not attempted: {len(self.not_attempted)} posts (Gemini calls stopped after repeated "
                "failures); they will be tried next run"
            )
        if self.build_incomplete:
            out.append("Build incomplete: this index version becomes searchable once every post has indexed")
        for post_id in self.stuck:
            out.append(f"Stuck: {post_id} has not indexed in {STUCK_AFTER_RUNS}+ runs")
        out.extend(self.notes)
        out.append(f"Index status: {self.status} in {self.elapsed_seconds:.1f}s")
        return out


@dataclass
class _Loaded:
    prepared: dict[str, Prepared]
    load_failed: dict[str, str]
    left_out: set[str]
    eligible: set[str]  # every post that loaded, chosen by --limit or not
    fetched_at: dict[str, str | None]
    boilerplate: Boilerplate


def load_posts(config: Config) -> tuple[dict[str, Post], dict[str, str], set[str]]:
    """Every eligible post from each source's manifest and posts/*.json, in config then
    manifest order: (posts, load failures, posts to keep as they are), all keyed by post id.
    A post whose manifest status is temporarily something else (a failed re-fetch, a run cut
    off between fetch and extract) but whose JSON is still on disk is kept: only posts gone
    from the archive are removed."""
    posts: dict[str, Post] = {}
    failed: dict[str, str] = {}
    keep: set[str] = set()
    for source in config.sources:
        manifest = load_manifest(source.manifest_path)
        keep |= {
            source.post_id(e.slug)
            for e in manifest.ordered()
            if e.status not in ELIGIBLE and Path(source.post_path(e.slug)).exists()
        }
        for entry in [e for e in manifest.ordered() if e.status in ELIGIBLE]:
            path = source.post_path(entry.slug)
            try:
                record = json.loads(Path(path).read_text(encoding="utf-8"))
                if not isinstance(record, dict):
                    raise ArchiveError("not a post record")
                if record.get("schema_version") == 1:
                    raise ArchiveError("an old-layout post file; run `archive migrate`")
                validate_post(record)
                posts[record["id"]] = Post.from_record(record)
            except (OSError, ValueError, ArchiveError) as e:
                failed[source.post_id(entry.slug)] = f"{type(e).__name__}: {e}"[:300]
    return posts, failed, keep


def blocking_failures(report: IndexReport) -> list[str]:
    """Posts whose failure stops a build going live or a swap: anything that failed for a
    reason a retry could fix, or wasn't attempted. Bad JSON and empty posts don't count."""
    failed = [pid for pid, v in report.failed.items() if v.split(":", 1)[0] not in PERMANENT_STAGES]
    return failed + report.not_attempted


class Indexer:
    """One index run. ``embedder`` and ``summarizer`` are created only if the run needs them,
    so a dry run never needs the API key. ``embedder_factory(model, dim)`` builds the embedder
    for the target generation's own model, which may differ from the config while a new
    version waits to be swapped in."""

    def __init__(
        self,
        config: Config,
        conn: psycopg.Connection,
        embedder_factory: Callable[[str, int], Any],
        summarizer_factory: Callable[[], Any] | None,
        on_post: PostCallback = _no_callback,
    ) -> None:
        self.config = config
        self.s = config.search
        self.conn = conn
        self.embedder_factory = embedder_factory
        self.summarizer_factory = summarizer_factory if self.s.summaries.enabled else None
        self.on_post = on_post
        self.model, self.dim = self.s.embedding_model, self.s.embedding_dimension  # set per run
        self.track_failures = True  # set per run

    # -- run ------------------------------------------------------------------------------------

    def run(
        self,
        options: IndexOptions,
        target: db.Generation | str | None = None,
        activate_first_build: bool = True,
    ) -> IndexReport:
        """Index into the active generation (or start the first build) by default.

        ``target="new"`` builds a fresh generation with the configured model (``--refresh``);
        a Generation updates that one (resuming a build, or catching up before a swap or
        rollback). Neither is activated here when ``activate_first_build`` is False:
        generations.py decides when to swap.

        Failure counters (``public.index_failures``) belong to the live index: only the default
        run reads and updates them, so building or catching up another version never skips
        posts because of the live one's failures, nor adds to its counters.
        """
        started = time.monotonic()
        report = IndexReport()
        with db.index_lock(self.conn):
            db.apply_migrations(self.conn)  # schema setup only; a dry run writes no data
            if not options.dry_run:
                self._abort_stale_runs()
            self.track_failures = target is None
            loaded = self._load(options.limit, report, record=self.track_failures and not options.dry_run)
            if target == "new":
                gen = None
            elif isinstance(target, db.Generation):
                gen = target
            else:
                gen = self._target(report)  # nothing is created until the checks below pass
            report.mode = "build" if gen is None or gen.status == "building" else "incremental"
            if gen is not None:
                self.model, self.dim = gen.embedding_model, gen.embedding_dim
            else:
                self.model, self.dim = self.s.embedding_model, self.s.embedding_dimension
            self._fingerprint_for_model(loaded)
            report.generation = gen.generation if gen else 0
            stored = self._stored(gen) if gen else {}
            failures = self._failures() if self.track_failures else {}
            plan = make_plan(
                loaded.prepared,
                stored,
                failures,
                keep=set(loaded.load_failed) | loaded.left_out,
                summaries_enabled=self.s.summaries.enabled,
                retry_failed=options.retry_failed,
                allow_mass_delete=options.allow_mass_delete,
                mass_delete_min=self.s.mass_delete_min,
                mass_delete_fraction=self.s.mass_delete_fraction,
            )
            report.unchanged, report.guarded, report.skipped = len(plan.unchanged), plan.guarded, plan.skipped
            chunks = {pid: self._chunks(loaded.prepared[pid]) for pid in plan.to_index}
            inputs = {pid: self._inputs(loaded.prepared[pid], chunks[pid]) for pid in plan.to_index}
            report.estimate = self._estimate(loaded, plan, inputs)
            if options.dry_run:
                self._dry_run_lines(plan, report)
                report.status = "dry-run"
                report.elapsed_seconds = time.monotonic() - started
                return report
            self._check_ceiling(report.estimate, options.yes)
            if gen is None:
                gen = db.create_generation(self.conn, self.model, self.dim)
                report.generation = gen.generation
            run_id = self._start_run(report.mode, gen.generation)
            try:
                self._index(gen, loaded, plan, chunks, inputs, report)
                self._remove(gen, plan.removed, report)
                self._save_boilerplate(gen, loaded.boilerplate)
                stored = self._stored(gen)
                self._verify(gen, loaded, stored, report)
                if gen.status == "building":
                    report.build_incomplete = not self._build_complete(report, loaded, stored)
                    if activate_first_build and not report.build_incomplete:
                        db.set_generation_status(self.conn, gen.generation, "ready")
                        db.activate_generation(self.conn, gen.generation)
                        log.info("generation %s is now active", gen.generation)
                if self.track_failures:
                    self._freshness(loaded, stored, report)
                self._gc()
                problems = report.failed or report.summaries_failed or report.not_attempted
                report.status = "partial" if problems or report.build_incomplete else "ok"
            except BaseException as e:
                report.status = "failed"
                self._finish_run(run_id, report, f"{type(e).__name__}: {e}")
                raise
            report.elapsed_seconds = time.monotonic() - started
            self._finish_run(run_id, report, None)
        return report

    # -- steps ----------------------------------------------------------------------------------

    def _load(self, limit: int | None, report: IndexReport, record: bool = True) -> _Loaded:
        # Boilerplate is always found across every eligible post, so --limit never changes
        # fingerprints; --limit only chooses which posts this run indexes (the rest are kept).
        posts, load_failed, kept = load_posts(self.config)
        for slug, problem in load_failed.items():
            report.failed[slug] = f"load: {problem}"
            if record:
                self._record_failure(slug, "load", problem, "")  # the live index's counters only
        per_source = boilerplate_by_source(posts, self.s)
        boilerplate = merge_boilerplate(per_source.values())
        chosen = list(posts)[:limit] if limit else list(posts)
        report.limited = len(chosen) < len(posts)
        left_out = (set(posts) - set(chosen)) | kept
        prepared: dict[str, Prepared] = {}
        for pid in chosen:
            post = posts[pid]
            cleaned = per_source[post.source].clean(post.sections, pid, warn=False)  # reported below
            report.boilerplate_paragraphs += cleaned.removed_paragraphs
            if cleaned.loss_fraction > LOSS_WARN_FRACTION:
                report.heavy_loss.append(pid)
            skipped = matching_sections(cleaned.sections, self.s.skip_headings)
            if skipped and len(skipped) == len(cleaned.sections):
                report.all_skipped.append(pid)  # nothing would be left: index it in full
                skipped = ()
            report.sections_skipped += len(skipped)
            report.no_parents += self.s.heading_path and not post.parents_known
            fp = post_fingerprint(post, cleaned.sections, self.s, skipped=skipped)
            prepared[pid] = Prepared(post, cleaned.sections, fp, cleaned.loss_fraction, skipped)
        fetched = {pid: p.fetched_at for pid, p in posts.items()}
        return _Loaded(prepared, load_failed, left_out, set(posts), fetched, boilerplate)

    def _fingerprint_for_model(self, loaded: _Loaded) -> None:
        """Fingerprints include the embedding input format of the version being written. _load
        uses the configured model's; when this run writes a version built with another model
        (the live Gemini version while a local one waits), recompute them for that model."""
        if input_format(self.model).version == input_format(self.s.embedding_model).version:
            return
        for pid, p in loaded.prepared.items():
            fp = post_fingerprint(p.post, p.sections, self.s, self.model, p.skipped)
            loaded.prepared[pid] = replace(p, fingerprint=fp)

    def _target(self, report: IndexReport) -> db.Generation | None:
        """The generation to update; None when the first build still has to create one.

        The live generation is updated with its own model. If the config names another model,
        that is fine only while a version built with it waits for ``--swap``; otherwise a new
        version is needed first (ModelChangedError)."""
        active = db.active_generation(self.conn)
        model, dim = self.s.embedding_model, self.s.embedding_dimension
        gens = db.list_generations(self.conn)
        if active is not None:
            if (active.embedding_model, active.embedding_dim) != (model, dim):
                waiting = [
                    g
                    for g in gens
                    if g.status in ("ready", "building")
                    and (g.embedding_model, g.embedding_dim) == (model, dim)
                ]
                if not waiting:
                    raise ModelChangedError(active, model, dim)
                report.notes.append(
                    f"Updated generation {active.generation} ({active.embedding_model}); generation "
                    f"{waiting[-1].generation} ({model}) is {waiting[-1].status}: finish it with "
                    "`archive index --refresh` or make it live with `archive index --swap`"
                )
            return active
        for gen in reversed(gens):
            if gen.status == "building" and (gen.embedding_model, gen.embedding_dim) == (model, dim):
                log.info("resuming the first build of generation %s", gen.generation)
                return gen
        return None

    def _stored(self, gen: db.Generation) -> dict[str, Stored]:
        rows = self.conn.execute(
            sql.SQL("SELECT post_id, fingerprint, summary_sha256 IS NOT NULL FROM {}.posts").format(
                sql.Identifier(gen.schema)
            )
        ).fetchall()
        return {r[0]: Stored(r[1], bool(r[2])) for r in rows}

    def _failures(self) -> dict[str, list[Failure]]:
        out: dict[str, list[Failure]] = {}
        for post_id, stage, attempts, fp in self.conn.execute(
            "SELECT post_id, stage, attempts, fingerprint FROM public.index_failures"
        ).fetchall():
            out.setdefault(post_id, []).append(Failure(stage, attempts, fp))
        return out

    def _chunks(self, p: Prepared) -> list[Chunk]:
        return split_passages(p.indexed, self.s)

    def _inputs(self, p: Prepared, chunks: list[Chunk]) -> list[str]:
        passage = input_format(self.model).passage
        title = p.post.title
        return [
            passage(title, fit_path(title, c.path, c.text) if self.s.heading_path else c.heading, c.text)
            for c in chunks
        ]

    def _search_heading(self, c: Chunk) -> str | None:
        return heading_line(c.path) if self.s.heading_path else c.heading

    def _subtitle(self, p: Prepared) -> str | None:
        """The subtitle to search with the summary row, when search.index_subtitle is on."""
        return (p.post.subtitle or None) if self.s.index_subtitle else None

    def _summary_input(self, p: Prepared, summary: str) -> str:
        subtitle = self._subtitle(p)
        text = f"{subtitle}\n{summary}" if subtitle else summary
        return input_format(self.model).summary(p.post.title, text)

    def _estimate(self, loaded: _Loaded, plan: Plan, inputs: dict[str, list[str]]) -> Estimate:
        """Tokens and cost for what isn't cached yet. Read-only: a dry run changes nothing."""
        texts = [t for pid in plan.to_index for t in inputs[pid]]
        cache = EmbeddingCache(self.conn, self.model, self.dim)
        embed_tokens, cached = cache.missing(texts)
        summaries_needed = summary_tokens = summaries_to_embed = 0
        if self.s.summaries.enabled:
            sc = self.s.summaries
            posts = [
                (loaded.prepared[pid].post.title, loaded.prepared[pid].sections)
                for pid in plan.to_index + plan.summary_only
            ]
            summary_cache = SummaryCache(self.conn)
            summaries_needed, summary_tokens = summary_cache.missing(sc.model, sc.thinking_level, posts)
            # A written summary is embedded again when the text around it changed (title, subtitle).
            keys = {
                pid: summary_key(sc.model, sc.thinking_level, p.post.title, p.sections)
                for pid, p in ((pid, loaded.prepared[pid]) for pid in plan.to_index + plan.summary_only)
            }
            written = summary_cache.get_many(sorted(set(keys.values())))
            again = [
                self._summary_input(loaded.prepared[pid], written[key])
                for pid, key in keys.items()
                if key in written
            ]
            again_tokens, again_cached = cache.missing(again)
            embed_tokens += again_tokens
            summaries_to_embed = len(again) - again_cached
        return Estimate(
            passages=len(texts),
            passages_cached=cached,
            embed_tokens=embed_tokens + summaries_needed * SUMMARY_EMBED_TOKENS,
            summaries=summaries_needed,
            summary_tokens=summary_tokens,
            embed_usd_per_million=0.0 if is_local_model(self.model) else self.s.embed_usd_per_million_tokens,
            local_embedding=is_local_model(self.model),
            summaries_to_embed=summaries_to_embed,
            summary_usd_per_million=self.s.summary_usd_per_million_tokens,
        )

    def _check_ceiling(self, estimate: Estimate, yes: bool) -> None:
        over = []
        if not estimate.local_embedding and estimate.embed_tokens > self.s.max_embed_tokens_per_run:
            over.append(f"embedding ~{estimate.embed_tokens:,} > {self.s.max_embed_tokens_per_run:,} tokens")
        if estimate.summary_tokens > self.s.summaries.max_tokens_per_run:
            over.append(
                f"summaries ~{estimate.summary_tokens:,} > {self.s.summaries.max_tokens_per_run:,} tokens"
            )
        if over and not yes:
            raise SpendingCeilingError(
                f"This run is over the spending ceiling ({'; '.join(over)}; ~${estimate.cost_usd:.2f}). "
                "Check with --dry-run, then re-run with --yes to go ahead."
            )

    def _dry_run_lines(self, plan: Plan, report: IndexReport) -> None:
        for pid in plan.new:
            self.on_post(pid, "index", "would index", "new")
        for pid in plan.changed:
            self.on_post(pid, "index", "would index", "changed")
        for pid in plan.summary_only:
            self.on_post(pid, "index", "would summarise", None)
        for pid in plan.removed:
            self.on_post(pid, "index", "would remove", None)

    @staticmethod
    def _build_complete(report: IndexReport, loaded: _Loaded, stored: dict[str, Stored]) -> bool:
        """A build is complete when every post that can be indexed is in it: nothing failed
        for a reason a retry could fix, nothing was left unattempted, and no post was left out
        (by --limit, or by an earlier limited run of this build). Posts that gave up after
        MAX_ATTEMPTS don't hold it back."""
        permanent = {pid for pid, v in report.failed.items() if v.split(":", 1)[0] in PERMANENT_STAGES}
        missing = loaded.eligible - set(stored) - permanent - set(report.skipped)
        return not missing and not blocking_failures(report)

    def _index(
        self,
        gen: db.Generation,
        loaded: _Loaded,
        plan: Plan,
        chunks: dict[str, list[Chunk]],
        inputs: dict[str, list[str]],
        report: IndexReport,
    ) -> None:
        todo = plan.to_index + plan.summary_only
        if not todo:
            return  # nothing to send: don't even create the API clients
        summary_only_ids = set(plan.summary_only)
        raw = self.embedder_factory(self.model, self.dim)
        if (raw.model, raw.dim) != (self.model, self.dim):
            raise IndexError_(
                f"embedder uses {raw.model} ({raw.dim}) but generation {gen.generation} "
                f"needs {self.model} ({self.dim})"
            )
        sha = getattr(raw, "weights_sha256", None)
        if is_local_model(self.model) and sha is not None:
            # first use records the weights; later runs refuse other weights under this name
            verify_weights(self.conn, self.model, sha(), record=True)
        embedder = CachedEmbedder(raw, EmbeddingCache(self.conn, raw.model, raw.dim))
        summarizer: CachedSummarizer | None = None
        if self.summarizer_factory is not None:
            summarizer = CachedSummarizer(self.summarizer_factory(), SummaryCache(self.conn))
        embed_down = summaries_down = False
        for pid in todo:
            p = loaded.prepared[pid]
            summary_only = pid in summary_only_ids
            if embed_down or (summary_only and summaries_down):
                # Embedding calls are stopped (or this post only needed a summary): nothing is
                # sent, so it isn't a failed attempt; it is simply tried next run.
                report.not_attempted.append(pid)
                self.on_post(pid, "index", "not attempted", "Gemini calls stopped for this run")
                continue
            post_chunks = [] if summary_only else chunks[pid]
            texts = [] if summary_only else list(inputs[pid])
            if not summary_only and not post_chunks:
                self._fail(pid, "chunk", "no text left after boilerplate removal", p, report)
                continue
            try:
                for text in texts:
                    check_input(text)
            except EmbeddingInputError as e:
                self._fail(pid, "chunk", str(e), p, report)
                continue
            summary: tuple[str, str] | None = None
            if summarizer is not None and not summaries_down:
                try:
                    summary = summarizer.summarize(p.post.title, p.sections)
                except GeminiAuthError:
                    raise
                except CircuitOpenError:
                    summaries_down = report.breaker_open = True
                    report.summaries_failed[pid] = "summary calls stopped for this run"
                except (SummaryError, GeminiError) as e:
                    self._fail(pid, SUMMARY_STAGE, str(e), p, report)
            elif summarizer is not None:
                report.summaries_failed[pid] = "summary calls stopped for this run"
            if summary is not None:
                texts.append(self._summary_input(p, summary[0]))
            if summary_only and summary is None:
                continue
            try:
                vectors = embedder.embed(texts)
                if summary_only:
                    assert summary is not None
                    self._write_summary(gen, p, summary, texts[-1], vectors[-1])
                else:
                    self._write_post(gen, p, post_chunks, texts, vectors, summary)
                    report.indexed.append(pid)
                    report.passages += len(post_chunks)
            except GeminiAuthError:
                raise
            except CircuitOpenError:
                embed_down = report.breaker_open = True
                report.not_attempted.append(pid)
                self.on_post(pid, "index", "not attempted", "Gemini calls stopped for this run")
                continue
            except GeminiError as e:
                self._fail(pid, SUMMARY_STAGE if summary_only else "embed", str(e), p, report)
                continue
            except psycopg.Error as e:
                self._fail(pid, "write", f"{type(e).__name__}: {e}", p, report)
                continue
            report.summaries += 1 if summary is not None else 0
            if self.track_failures:
                self._clear_failures(pid, summary_ok=summary is not None or summarizer is None)
            self.on_post(pid, "index", "summarised" if summary_only else "indexed", None)
        if summarizer is not None:
            summarizer.flush()
        st = embedder.stats
        report.cache_hits, report.tokens_sent, report.embedded = st.cache_hits, st.tokens, st.embedded

    def _fail(self, pid: str, stage: str, problem: str, p: Prepared, report: IndexReport) -> None:
        if stage == SUMMARY_STAGE:
            report.summaries_failed[pid] = problem
        else:
            report.failed[pid] = f"{stage}: {problem}"
        if self.track_failures:
            self._record_failure(pid, stage, problem, p.fingerprint)
        self.on_post(pid, stage, "failed", problem)

    def _post_row(self, p: Prepared, summary_key: str | None) -> tuple[Any, ...]:
        post = p.post
        return (
            post.id,
            post.source,
            post.title,
            post.subtitle,
            post.url,
            post.author,
            post.published_date,
            list(post.categories),
            post.word_count,
            post.status,
            p.fingerprint,
            summary_key,
            post.fetched_at,
        )

    def _passage_row(
        self,
        p: Prepared,
        passage_id: str,
        kind: str,
        n: int,
        heading: str | None,
        body: str,
        text: str,
        vec: np.ndarray,
        search_heading: str | None,
    ) -> tuple[Any, ...]:
        """``heading`` is shown in results; ``search_heading`` is what keyword search matches
        with the heading's weight."""
        return (
            passage_id,
            p.post.id,
            p.post.source,
            kind,
            n,
            heading,
            body,
            p.post.title,
            fold(p.post.title),
            fold(search_heading) if search_heading else None,
            fold(body),
            p.post.published_date,
            list(p.post.categories),
            len(body.split()),
            text_key(text),
            HalfVector(vec),
        )

    def _summary_row(self, p: Prepared, summary: str, text: str, vec: np.ndarray) -> tuple[Any, ...]:
        return self._passage_row(
            p, f"{p.post.id}#summary", "summary", -1, None, summary, text, vec, self._subtitle(p)
        )

    def _write_post(
        self,
        gen: db.Generation,
        p: Prepared,
        chunks: Sequence[Chunk],
        texts: Sequence[str],
        vectors: Sequence[np.ndarray],
        summary: tuple[str, str] | None,
    ) -> None:
        """``texts``/``vectors``: one per chunk, then the summary's when there is one."""
        expected = len(chunks) + (1 if summary is not None else 0)
        if len(texts) != expected or len(vectors) != expected:
            raise EmbeddingResponseError(
                f"expected {expected} embeddings for {p.post.id}, got {len(vectors)}"
            )
        schema = sql.Identifier(gen.schema)
        rows = [
            self._passage_row(
                p, f"{p.post.id}#{c.n}", "passage", c.n, c.heading, c.text, t, v, self._search_heading(c)
            )
            for c, t, v in zip(chunks, texts, vectors, strict=False)  # lengths checked above
        ]
        if summary is not None:
            rows.append(self._summary_row(p, summary[0], texts[-1], vectors[-1]))
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute(sql.SQL("DELETE FROM {}.passages WHERE post_id = %s").format(schema), (p.post.id,))
            cur.execute(
                _UPSERT_POST.format(schema=schema), self._post_row(p, summary[1] if summary else None)
            )
            cur.executemany(_INSERT_PASSAGE.format(schema=schema), rows)

    def _write_summary(
        self, gen: db.Generation, p: Prepared, summary: tuple[str, str], text: str, vec: np.ndarray
    ) -> None:
        schema = sql.Identifier(gen.schema)
        row = self._summary_row(p, summary[0], text, vec)
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute(
                sql.SQL("DELETE FROM {}.passages WHERE post_id = %s AND kind = 'summary'").format(schema),
                (p.post.id,),
            )
            cur.execute(_INSERT_PASSAGE.format(schema=schema), row)
            cur.execute(
                sql.SQL("UPDATE {}.posts SET summary_sha256 = %s WHERE post_id = %s").format(schema),
                (summary[1], p.post.id),
            )

    def _remove(self, gen: db.Generation, removed: list[str], report: IndexReport) -> None:
        if not removed:
            return
        self.conn.execute(
            sql.SQL("DELETE FROM {}.posts WHERE post_id = ANY(%s)").format(sql.Identifier(gen.schema)),
            (removed,),
        )
        if self.track_failures:
            self.conn.execute("DELETE FROM public.index_failures WHERE post_id = ANY(%s)", (removed,))
        report.removed = removed
        for pid in removed:
            self.on_post(pid, "index", "removed", None)

    def _save_boilerplate(self, gen: db.Generation, boilerplate: Boilerplate) -> None:
        schema = sql.Identifier(gen.schema)
        with self.conn.transaction(), self.conn.cursor() as cur:
            cur.execute(sql.SQL("DELETE FROM {}.boilerplate").format(schema))
            cur.executemany(
                sql.SQL(
                    "INSERT INTO {}.boilerplate (cluster_id, para_sha256, post_count, sample) "
                    "VALUES (%s, %s, %s, %s)"
                ).format(schema),
                [(c.cluster_id, key, c.post_count, c.sample) for c in boilerplate.clusters for key in c.keys],
            )

    def _verify(
        self, gen: db.Generation, loaded: _Loaded, stored: dict[str, Stored], report: IndexReport
    ) -> None:
        skip = set(report.failed) | set(report.skipped) | set(report.not_attempted)
        missing = Stored("", False)
        wrong = [
            pid
            for pid, p in loaded.prepared.items()
            if pid not in skip and stored.get(pid, missing).fingerprint != p.fingerprint
        ]
        if wrong:
            raise VerifyError(
                f"{len(wrong)} posts don't match the archive after indexing: {', '.join(wrong[:5])}"
            )
        schema = sql.Identifier(gen.schema)
        empty = self.conn.execute(
            sql.SQL(
                "SELECT p.post_id FROM {s}.posts p WHERE NOT EXISTS "
                "(SELECT 1 FROM {s}.passages x WHERE x.post_id = p.post_id AND x.kind = 'passage')"
            ).format(s=schema)
        ).fetchall()
        if empty:
            raise VerifyError(f"{len(empty)} indexed posts have no passages: {empty[0][0]}")
        sample = self.conn.execute(
            sql.SQL("SELECT passage_id, search_body, embedding FROM {}.passages LIMIT 1").format(schema)
        ).fetchone()
        if sample is None:
            return
        word = next((w for w in sample[1].split() if w.isalpha() and len(w) > 3), None)
        if word:
            hit = self.conn.execute(
                sql.SQL("SELECT 1 FROM {}.passages WHERE search_body ||| %s LIMIT 1").format(schema), (word,)
            ).fetchone()
            if hit is None:
                raise VerifyError("the keyword index returned nothing for a word that is in the store")
        near = self.conn.execute(
            sql.SQL("SELECT passage_id FROM {}.passages ORDER BY embedding <=> %s LIMIT 1").format(schema),
            (sample[2],),
        ).fetchone()
        if near is None:
            raise VerifyError("vector search returned nothing")

    def _freshness(self, loaded: _Loaded, stored: dict[str, Stored], report: IndexReport) -> None:
        failures = self._failures()
        eligible = set(loaded.prepared) | set(loaded.load_failed)
        for pid in sorted(eligible - set(stored)):
            report.unindexed.append((pid, loaded.fetched_at.get(pid)))
            attempts = max((f.attempts for f in failures.get(pid, []) if f.stage != SUMMARY_STAGE), default=0)
            if attempts >= STUCK_AFTER_RUNS:
                report.stuck.append(pid)

    def _gc(self) -> None:
        days = self.s.cache_retention_days
        schemas = [g.schema for g in db.list_generations(self.conn)]  # never empty: we just indexed one
        refs = sql.SQL(" UNION ALL ").join(
            sql.SQL("SELECT embed_sha256 AS k FROM {}.passages").format(sql.Identifier(s)) for s in schemas
        )
        post_refs = sql.SQL(" UNION ALL ").join(
            sql.SQL("SELECT summary_sha256 AS k FROM {}.posts").format(sql.Identifier(s)) for s in schemas
        )
        self.conn.execute(
            sql.SQL(
                "DELETE FROM public.embedding_cache WHERE last_used_at < now() - make_interval(days => %s) "
                "AND embed_sha256 NOT IN (SELECT k FROM ({}) r WHERE k IS NOT NULL)"
            ).format(refs),
            (days,),
        )
        self.conn.execute(
            sql.SQL(
                "DELETE FROM public.summary_cache WHERE last_used_at < now() - make_interval(days => %s) "
                "AND summary_sha256 NOT IN (SELECT k FROM ({}) r WHERE k IS NOT NULL)"
            ).format(post_refs),
            (days,),
        )

    # -- bookkeeping ----------------------------------------------------------------------------

    def _abort_stale_runs(self) -> None:
        n = self.conn.execute(
            "UPDATE public.index_runs SET status = 'aborted', finished_at = now(), "
            "error = coalesce(error, 'run ended without finishing (crash or kill)') WHERE status = 'running'"
        ).rowcount
        if n:
            log.warning("marked %s unfinished index run(s) as aborted", n)

    def _start_run(self, mode: str, generation: int) -> int:
        row = self.conn.execute(
            "INSERT INTO public.index_runs (mode, generation) VALUES (%s, %s) RETURNING run_id",
            (mode, generation),
        ).fetchone()
        assert row is not None
        return int(row[0])

    def _finish_run(self, run_id: int, report: IndexReport, error: str | None) -> None:
        if self.conn.closed:
            return
        try:
            self.conn.execute(
                "UPDATE public.index_runs SET finished_at = now(), status = %s, counts = %s, error = %s "
                "WHERE run_id = %s",
                (report.status, json.dumps(report.counts()), error, run_id),
            )
        except psycopg.Error:
            log.warning("could not record the end of index run %s", run_id)

    def _record_failure(self, pid: str, stage: str, problem: str, fingerprint: str) -> None:
        self.conn.execute(
            "INSERT INTO public.index_failures (post_id, stage, error, fingerprint) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (post_id, stage) DO UPDATE SET error = EXCLUDED.error, last_attempt = now(), "
            "attempts = CASE WHEN index_failures.fingerprint = EXCLUDED.fingerprint "
            "THEN index_failures.attempts + 1 ELSE 1 END, fingerprint = EXCLUDED.fingerprint",
            (pid, stage, problem[:2000], fingerprint),
        )

    def _clear_failures(self, pid: str, summary_ok: bool) -> None:
        if summary_ok:
            self.conn.execute("DELETE FROM public.index_failures WHERE post_id = %s", (pid,))
        else:
            self.conn.execute(
                "DELETE FROM public.index_failures WHERE post_id = %s AND stage <> %s", (pid, SUMMARY_STAGE)
            )


_UPSERT_POST = sql.SQL(
    "INSERT INTO {schema}.posts (post_id, source, title, subtitle, url, author, published_date, categories, "
    "word_count, status, fingerprint, summary_sha256, fetched_at, indexed_at) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now()) ON CONFLICT (post_id) DO UPDATE SET "
    "source = EXCLUDED.source, title = EXCLUDED.title, subtitle = EXCLUDED.subtitle, url = EXCLUDED.url, "
    "author = EXCLUDED.author, "
    "published_date = EXCLUDED.published_date, categories = EXCLUDED.categories, "
    "word_count = EXCLUDED.word_count, status = EXCLUDED.status, fingerprint = EXCLUDED.fingerprint, "
    "summary_sha256 = EXCLUDED.summary_sha256, fetched_at = EXCLUDED.fetched_at, indexed_at = now()"
)
_INSERT_PASSAGE = sql.SQL(
    "INSERT INTO {schema}.passages (passage_id, post_id, source, kind, n, heading, body, title, "
    "search_title, search_heading, search_body, published_date, categories, word_count, embed_sha256, "
    "embedding) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
)


def utc_age(iso: str | None) -> str:
    if not iso:
        return "unknown"
    try:
        then = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso
    hours = (datetime.now(UTC) - then).total_seconds() / 3600
    return f"{hours / 24:.0f} days ago" if hours >= 48 else f"{hours:.0f} hours ago"


__all__ = [
    "MAX_ATTEMPTS",
    "PERMANENT_STAGES",
    "IndexError_",
    "IndexOptions",
    "IndexReport",
    "Indexer",
    "ModelChangedError",
    "SpendingCeilingError",
    "VerifyError",
    "blocking_failures",
    "load_posts",
]


def _needs_gemini(conn: psycopg.Connection, config: Config, options: IndexOptions) -> bool:
    """Whether this run calls Gemini: summaries, a Gemini model in the config, a live Gemini
    version (a plain run updates it; a swap's quality gate embeds its queries), or a rollback to
    a Gemini version (it is caught up first)."""
    s = config.search
    if s.summaries.enabled or not is_local_model(s.embedding_model):
        return True
    try:
        gens = [db.active_generation(conn)]
        if options.rollback:
            gens.append(db.latest_retired(conn))
    except psycopg.errors.UndefinedTable:  # a fresh database: nothing built yet
        conn.rollback()
        return False
    return any(g is not None and not is_local_model(g.embedding_model) for g in gens)


def index_archive(config: Config, options: IndexOptions, on_post: PostCallback = _no_callback) -> IndexReport:
    """Run ``archive index``: real Gemini clients (created only when needed), writer connection.

    Raises:
        MissingGeminiKeyError: no key, the run needs Gemini (summaries, a Gemini model, or a
            live or rollback-target Gemini version) and isn't a dry run (nothing is changed).
        LocalModelError: the local model is missing, can't load, or its weights changed.
        DatabaseError, IndexBusyError, ModelChangedError, SpendingCeilingError, VerifyError.
    """
    from .embedders import LocalModels, embedder_for
    from .gemini import GeminiClient, MissingGeminiKeyError
    from .summaries import GeminiSummarizer

    s = config.search
    # the indexer records each local model's weights hash on first use (Indexer._index)
    embedder = embedder_for(config, for_queries=False, local=LocalModels(config))

    def summarizer() -> GeminiSummarizer:
        client = GeminiClient(
            config.gemini_api_key,
            rpm=s.summary_rpm,
            tpm=s.summary_tpm,
            breaker_failures=s.circuit_breaker_failures,
            timeout_seconds=s.gemini_timeout_seconds,
        )
        return GeminiSummarizer(client, s.summaries.model, s.summaries.thinking_level)

    with db.connect(config, "writer") as conn:
        if not options.dry_run and not config.gemini_api_key and _needs_gemini(conn, config, options):
            raise MissingGeminiKeyError()  # before anything is read or written
        if not (options.refresh or options.swap or options.rollback):
            return Indexer(config, conn, embedder, summarizer, on_post).run(options)
        from .evaluate import gate_for
        from .generations import Generations, no_gate

        will_swap = not options.dry_run and (options.swap or (options.refresh and not options.no_swap))
        gate = gate_for(config) if will_swap else None  # only swaps are gated
        gens = Generations(
            config, conn, lambda: Indexer(config, conn, embedder, summarizer, on_post), gate=gate or no_gate
        )
        if options.rollback:
            result = gens.rollback(options)
        elif options.swap:
            result = gens.swap(options, force=options.force)
        else:
            result = gens.refresh(options, swap=not options.no_swap, force=options.force)
        if result.gate:
            result.report.notes.append(
                f"Quality gate: candidate recall@10 {result.gate[0]:.1f} vs live {result.gate[1]:.1f}"
            )
        result.report.notes.append(result.summary())
        return result.report
