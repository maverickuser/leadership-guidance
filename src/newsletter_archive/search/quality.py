"""Data quality report (spec hybrid-search, "Data quality report"): exact counts of damaged or
missing text in what search indexes, so a change to extraction or splitting can be checked
before and after. ``scripts/data_quality.py`` prints it.

It reads the saved pages, the post files and the config, and nothing else: no database, no
network. It never prints or saves post text, only counts and post ids.

The page is the reference. Its words and headings are read here with plain HTML rules, not with
the extractor, so the report can catch the extractor's own mistakes.
"""

from __future__ import annotations

import copy
import json
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bs4 import Tag

from ..config import Config
from ..errors import ArchiveError
from ..platforms import get_platform
from .chunking import Chunk
from .indexer import load_posts
from .models import Post, Section
from .planner import Prepared
from .prepare import boilerplate_by_source, matching_sections, sections_to_skip, split_passages
from .rerank import RerankerUnavailableError, document_text, format_pair, pair_counter
from .text import normalize_for_matching, paragraphs, squash

BLOCK_TAGS = (
    "br", "p", "li", "ul", "ol", "dl", "dt", "dd", "blockquote", "div", "section", "article", "aside",
    "header", "footer", "main", "nav", "address", "details", "summary", "figure", "figcaption", "table",
    "caption", "thead", "tbody", "tfoot", "tr", "td", "th", "pre", "h1", "h2", "h3", "h4", "h5", "h6", "hr",
)  # fmt: skip
HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")
MAX_JOINED = 4  # an extracted word counts as joined when it is 2 to this many page words run together
QUESTION = " ".join(["word"] * 20)  # room left for the question when checking the re-ranker's limit
WORKERS = 6
PAIR_BATCH = 500

# metric -> (what the table calls it, what its numbers count)
METRICS = {
    "joined_words": "joined words",
    "lost_headings": "headings missing from the index",
    "no_path": "passages without their parent headings",
    "skip_list": "sections on the skip list still indexed",
    "hidden_subtitle": "subtitles search can't see",
    "cut_short": "passages the re-ranker cuts short",
}
PAGE_METRICS = ("joined_words", "lost_headings", "no_path")  # these need the saved page
Counts = dict[str, dict[str, int]]  # metric -> post id -> how many
CountTokens = Callable[[Sequence[str]], list[int]]


class QualityError(ArchiveError):
    """The report can't be made, or the earlier report can't be read."""


# -- the page ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Page:
    """What the saved page shows: its words in order, and its headings with those above them."""

    words: tuple[str, ...]
    headings: tuple[Section, ...]  # heading and parents; no text


def read_page(article: Tag) -> Page:
    """The words and headings of a cleaned article, with every block kept apart."""
    body = copy.copy(article)
    for el in body.find_all(BLOCK_TAGS):
        el.insert_before(" ")
        el.insert_after(" ")
    headings: list[Section] = []
    above: list[tuple[int, str]] = []
    for el in body.find_all(HEADINGS):
        text, level = squash(el.get_text()), int(el.name[1])
        if not text:
            continue
        while above and above[-1][0] >= level:
            above.pop()
        headings.append(Section(text, "", tuple(h for _, h in above)))
        above.append((level, text))
    return Page(tuple(body.get_text().split()), tuple(headings))


def joined_words(extracted: Iterable[str], page_words: Sequence[str]) -> int:
    """How many extracted words are neighbouring page words run together."""
    known = set(page_words)
    unknown = Counter(w for w in extracted if w not in known)
    if not unknown:
        return 0
    runs = {
        "".join(page_words[i : i + n])
        for n in range(2, MAX_JOINED + 1)
        for i in range(len(page_words) - n + 1)
    }
    return sum(n for word, n in unknown.items() if word in runs)


# -- one post ------------------------------------------------------------------------------------


def _shown(chunks: Iterable[Chunk]) -> set[str]:
    """Every heading a post's passages carry: their own, those in their path, and heading lines
    kept in the text (a line may hold a path, "A > B")."""
    found: set[str] = set()
    for c in chunks:
        found.update(normalize_for_matching(h) for h in (*c.path, c.heading or ""))
        for para in paragraphs(c.text):
            names = para.split(" > ")  # a heading may hold " > " itself, so try every run
            found.update(
                normalize_for_matching(" > ".join(names[i:j]))
                for i in range(len(names))
                for j in range(i + 1, len(names) + 1)
            )
    return found


def check_headings(
    page: Page, chunks: Sequence[Chunk], skip_headings: Sequence[str], boilerplate: Iterable[str] = ()
) -> tuple[int, int]:
    """(page headings that reach no passage, passages whose heading sits under another one on the
    page but that don't carry it). Skipped sections are left out, and so are the ``boilerplate``
    headings: those whose whole text the boilerplate filter removed. A heading used twice in a post
    counts once, and is taken as nested only if it always is."""
    shown = _shown(chunks)
    skipped = set(matching_sections(page.headings, skip_headings))
    wanted = {
        normalize_for_matching(h.heading or "") for i, h in enumerate(page.headings) if i not in skipped
    }
    top_level = {normalize_for_matching(h.heading or "") for h in page.headings if not h.parents}
    nested = {normalize_for_matching(h.heading or "") for h in page.headings} - top_level
    # After a merge, a passage can start in a later section than the one its heading names.
    names = [c.path[-1] if c.path else c.heading for c in chunks if len(c.path) < 2]
    no_path = sum(1 for name in names if name and normalize_for_matching(name) in nested)
    removed = {normalize_for_matching(h) for h in boilerplate}
    return len(wanted - {""} - removed - shown), no_path


def _emptied(post: Post, prepared: Prepared) -> set[str]:
    """Headings whose whole section was boilerplate, so nothing is left to index under them."""
    return {h for s in post.sections for h in s.path} - {h for s in prepared.sections for h in s.path}


# -- the report ----------------------------------------------------------------------------------


@dataclass
class QualityReport:
    posts: dict[str, int] = field(default_factory=dict)  # source -> posts
    passages: dict[str, int] = field(default_factory=dict)  # source -> passages
    counts: Counts = field(default_factory=dict)
    checked: dict[str, int] = field(default_factory=dict)  # source -> posts compared with their page
    not_checked: list[str] = field(default_factory=list)  # posts whose page can't be read
    notes: list[str] = field(default_factory=list)

    def add(self, metric: str, post_id: str, n: int) -> None:
        found = self.counts.setdefault(metric, {})
        if n:
            found[post_id] = n

    def total(
        self, metric: str, source: str | None = None, leave_out: Iterable[str] = ()
    ) -> tuple[int, int] | None:
        """(posts affected, places), or None when it wasn't measured."""
        checked = sum(self.checked.values()) if source is None else self.checked.get(source, 0)
        if metric not in self.counts or (metric in PAGE_METRICS and not checked):
            return None
        found = [
            n
            for pid, n in self.counts[metric].items()
            if source in (None, pid.split("/", 1)[0]) and pid not in leave_out
        ]
        return len(found), sum(found)

    def lines(self, before: QualityReport | None = None) -> list[str]:
        def cell(now: str, then: str | None) -> str:
            return now if then is None else f"{then} -> {now}"

        def shown(report: QualityReport, metric: str, source: str | None) -> str:
            t = report.total(metric, source, unread if metric in PAGE_METRICS else ())
            return "not measured" if t is None else f"{t[1]:,} in {t[0]:,} posts"

        def size(report: QualityReport, source: str | None) -> str:
            def count(d: dict[str, int]) -> int:
                return sum(d.values()) if source is None else d.get(source, 0)

            return f"{count(report.posts):,} posts, {count(report.passages):,} passages"

        # A page that only one of the two runs could read would look like a change.
        unread = {*self.not_checked, *before.not_checked} if before else set()
        out = ["Data quality" + (" (before -> after)" if before else "")]
        sources: list[str | None] = [None, *sorted(self.posts)] if len(self.posts) > 1 else [None]
        for source in sources:
            size_then = size(before, source) if before else None
            out += ["", f"{source or 'all'}: {cell(size(self, source), size_then)}"]
            for metric, label in METRICS.items():
                then = shown(before, metric, source) if before else None
                out.append(f"  {label:<42} {cell(shown(self, metric, source), then)}")
        if self.not_checked:
            out += ["", f"Not checked against their page: {', '.join(self.not_checked)}"]
        if unread:
            out.append("note: joined words and headings leave out every post that either run couldn't check")
        return out + [f"note: {n}" for n in self.notes]

    def to_dict(self) -> dict[str, Any]:
        return {
            "posts": self.posts,
            "passages": self.passages,
            "counts": self.counts,
            "checked": self.checked,
            "not_checked": self.not_checked,
            "notes": self.notes,
        }


def load_report(path: Path) -> QualityReport:
    """A report saved with ``--json``."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return QualityReport(
            data["posts"],
            data["passages"],
            data["counts"],
            data["checked"],
            data["not_checked"],
            data["notes"],
        )
    except (OSError, ValueError, KeyError, TypeError):
        raise QualityError(f"{path} is not a saved data quality report (save one with --json)") from None


@dataclass(frozen=True)
class _PageJob:
    post_id: str
    platform: str
    raw: Path
    prefixes: tuple[str, ...]
    words: tuple[str, ...]  # the post file's words


def _file_words(post: Post) -> tuple[str, ...]:
    """Every word of a post file, with each heading that has no section of its own once."""
    own = {s.heading for s in post.sections}
    above = dict.fromkeys(h for s in post.sections for h in s.parents if h not in own)
    texts = [*above, *(t for s in post.sections for t in (s.heading or "", s.text))]
    return tuple(w for t in texts for w in t.split())


def _check_page(job: _PageJob) -> tuple[str, Page | None, int]:
    """(post id, the page's headings, joined words). Runs in a worker process; the page is None
    when it is missing, has no article or can't be parsed."""
    try:
        html = job.raw.read_text(encoding="utf-8")
        article = get_platform(job.platform).article_body(html, job.prefixes)
        if article is None:
            return job.post_id, None, 0
        page = read_page(article)
        return job.post_id, Page((), page.headings), joined_words(job.words, page.words)
    except Exception:  # one bad page must not stop the report; it is listed as not checked
        return job.post_id, None, 0


def prepared_posts(config: Config, posts: dict[str, Post]) -> tuple[dict[str, Prepared], set[str]]:
    """Each post cleaned and skipped the way the indexer does it, and the posts indexed in full
    because every section is on the skip list."""
    boilerplate = boilerplate_by_source(posts, config.search)
    out, in_full = {}, set()
    for pid, post in posts.items():
        cleaned = boilerplate[post.source].clean(post.sections, pid, warn=False).sections
        skipped, all_matched = sections_to_skip(cleaned, config.search.skip_headings)
        if all_matched:
            in_full.add(pid)
        out[pid] = Prepared(post, cleaned, "", skipped=skipped)
    return out, in_full


def measure(
    config: Config,
    skip_headings: Sequence[str] = (),
    count_tokens: tuple[CountTokens, int] | None = None,
    workers: int = WORKERS,
) -> QualityReport:
    """Count every kind of damage in the archive as it would be indexed with this config.

    ``skip_headings`` is the list to count against when the config has none yet, so a report
    made before the list is switched on can show what it will remove.
    """
    s = config.search
    posts, failed, kept = load_posts(config)
    if not posts:
        raise QualityError("no post files found; run `archive extract` first")
    report = QualityReport(not_checked=sorted(failed))
    if kept:
        report.notes.append(
            f"not counted, though still in the index: {', '.join(sorted(kept))} (their last fetch or "
            "extraction failed)"
        )
    old = sum(not p.parents_known for p in posts.values())
    if old:
        report.notes.append(
            f"{old} posts have no parent headings yet, so sections under a skip-list heading may be "
            "missed; run `archive extract`"
        )
    listed = skip_headings or s.skip_headings
    sources = {src.id: src for src in config.sources}
    prepared, in_full = prepared_posts(config, posts)
    chunks = {pid: split_passages(p.indexed, s) for pid, p in prepared.items()}

    def job(pid: str, post: Post) -> _PageJob:
        src = sources[post.source]
        raw = src.raw_path(pid.split("/", 1)[1])
        return _PageJob(pid, src.platform, raw, src.boilerplate_prefixes, _file_words(post))

    jobs = [job(pid, post) for pid, post in posts.items()]
    for metric in METRICS:
        if (metric != "cut_short" or count_tokens is not None) and (metric != "skip_list" or listed):
            report.counts[metric] = {}
    if workers > 1:
        with ProcessPoolExecutor(workers) as pool:
            pages = list(pool.map(_check_page, jobs, chunksize=8))
    else:
        pages = [_check_page(j) for j in jobs]
    for pid, page, joined in pages:
        source = posts[pid].source
        report.posts[source] = report.posts.get(source, 0) + 1
        report.passages[source] = report.passages.get(source, 0) + len(chunks[pid])
        if listed:
            report.add("skip_list", pid, len(matching_sections(prepared[pid].indexed, listed)))
        hidden = bool(posts[pid].subtitle) and not (s.index_subtitle and s.summaries.enabled)
        report.add("hidden_subtitle", pid, int(hidden))
        if page is None:
            report.not_checked.append(pid)
            continue
        report.checked[source] = report.checked.get(source, 0) + 1
        skipped = () if pid in in_full else s.skip_headings
        lost, no_path = check_headings(page, chunks[pid], skipped, _emptied(posts[pid], prepared[pid]))
        report.add("joined_words", pid, joined)
        report.add("lost_headings", pid, lost)
        report.add("no_path", pid, no_path)
    if count_tokens is not None:
        _count_cut_short(report, posts, chunks, *count_tokens)
    if not listed:
        report.notes.append("no skip list given (--skip-headings FILE), so it isn't measured")
    return report


def _count_cut_short(
    report: QualityReport,
    posts: dict[str, Post],
    chunks: dict[str, list[Chunk]],
    count: CountTokens,
    room: int,
) -> None:
    rows = [(pid, c) for pid, cs in chunks.items() for c in cs]
    over: Counter[str] = Counter()
    for i in range(0, len(rows), PAIR_BATCH):
        batch = rows[i : i + PAIR_BATCH]
        pairs = [format_pair(QUESTION, document_text(posts[p].title, c.heading, c.text)) for p, c in batch]
        over.update(p for (p, _), n in zip(batch, count(pairs), strict=True) if n > room)
    report.counts["cut_short"] = dict(over)


def read_skip_file(path: Path) -> tuple[str, ...]:
    """A planned skip list: one heading per line."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as e:
        raise QualityError(f"can't read {path}: {e.strerror}") from None
    return tuple(line.strip() for line in lines if normalize_for_matching(line))


def run(
    config: Config,
    *,
    json_path: Path | None = None,
    before_path: Path | None = None,
    skip_file: Path | None = None,
    tokenizer: bool = True,
    workers: int = WORKERS,
) -> int:
    """Make and print the report; returns the exit code."""
    try:
        if json_path and not json_path.parent.is_dir():
            raise QualityError(f"the folder for {json_path} doesn't exist; create it first")
        before = load_report(before_path) if before_path else None
        listed = read_skip_file(skip_file) if skip_file else ()
        counter, note = None, None
        if tokenizer:
            try:
                counter = pair_counter(config.search.reranker_model, config.output_dir / "models")
            except RerankerUnavailableError as e:
                note = f"passages cut short weren't measured: {e}"
        report = measure(config, listed, counter, workers)
        if note:
            report.notes.append(note)
    except ArchiveError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    print("\n".join(report.lines(before)))
    if json_path:
        try:
            json_path.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
        except OSError as e:
            print(f"Error: can't write {json_path}: {e.strerror}", file=sys.stderr)
            return 1
    return 0
