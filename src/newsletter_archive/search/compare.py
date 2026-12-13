"""Compare two saved search evaluation reports question by question (spec hybrid-search,
"Before and after comparison"): ``scripts/eval_search.py --compare-reports BEFORE AFTER``.

Reads only the two JSON files: no search, no database, no Gemini. Both runs asked the same
questions, so each question is compared with itself, and the 95% interval comes from resampling
those differences (paired bootstrap, fixed seed: the same files always give the same numbers).
When only a few questions changed that interval is too narrow (4 won and none lost always clears
zero), so a verdict also needs a sign-flip test to say chance is unlikely.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .evaluate import PREPARATION_SETTINGS, RETURNED, TYPES, EvalFileError, K

RESAMPLES = 10_000
SEED = 20261213
MIN_QUESTIONS = 10  # fewer than this: an interval would claim more than the data can say
SIGNIFICANCE = 0.05  # a verdict needs a sign-flip p-value below this (at least 6 questions changed)
EPSILON = 1e-9  # differences this small are rounding, not a change
OVERALL = "overall"
RECALL, MRR, PASSAGE_HIT = f"recall@{K}", "MRR", f"passage hit@{K}"


def paired_interval(
    diffs: Sequence[float], resamples: int = RESAMPLES, seed: int = SEED
) -> tuple[float, float, float]:
    """(mean, low, high): the mean difference and its 95% bootstrap interval over questions."""
    if not diffs:
        raise ValueError("no differences to compare")
    values = np.asarray(diffs, dtype=float)
    picks = np.random.default_rng(seed).integers(0, len(values), size=(resamples, len(values)))
    low, high = np.percentile(values[picks].mean(axis=1), [2.5, 97.5])
    return float(values.mean()), float(low), float(high)


def sign_flip_p(diffs: Sequence[float], resamples: int = RESAMPLES, seed: int = SEED) -> float:
    """How often chance alone gives a mean difference at least this large, either way: if the
    change did nothing, each question was as likely to move up as down. Unchanged questions
    don't count as evidence."""
    changed = np.asarray([d for d in diffs if abs(d) > EPSILON], dtype=float)
    if not len(changed):
        return 1.0
    signs = np.random.default_rng(seed).choice([-1.0, 1.0], size=(resamples, len(changed)))
    as_large = np.abs(signs @ changed) >= abs(changed.sum()) - EPSILON
    return (int(as_large.sum()) + 1) / (resamples + 1)


@dataclass(frozen=True)
class Change:
    """One metric over one group of questions (all of them, or one type)."""

    metric: str
    group: str
    n: int
    before: float
    after: float
    diff: float
    interval: tuple[float, float] | None  # None: too few questions
    p: float | None  # sign-flip test; None: too few questions
    won: tuple[str, ...]  # question ids that scored higher afterwards
    lost: tuple[str, ...]

    @property
    def verdict(self) -> str:
        if self.interval is None or self.p is None:
            return "too few questions to say"
        low, high = self.interval
        if self.p >= SIGNIFICANCE:
            return "no clear change"
        return "better" if low > EPSILON else "worse" if high < -EPSILON else "no clear change"


@dataclass
class Comparison:
    questions: int
    summaries: bool
    changes: list[Change] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        variant = "with summaries" if self.summaries else "passages only"
        out = [f"Before and after: {self.questions} questions, returned results, {variant}"]
        out += [f"note: {n}" for n in self.notes] + [f"warning: {w}" for w in self.warnings]
        for metric in dict.fromkeys(c.metric for c in self.changes):
            rows = [c for c in self.changes if c.metric == metric]
            head = f"{metric:<15} {'n':>4} {'before':>7} {'after':>7} {'points':>7}"
            out += ["", f"{head}   {'95% interval':<16} {'p':>5}  verdict"]
            for c in rows:
                spread = f"{100 * c.interval[0]:+.1f} to {100 * c.interval[1]:+.1f}" if c.interval else "-"
                p = "-" if c.p is None else f"{c.p:.3f}"
                out.append(
                    f"  {c.group:<13} {c.n:>4} {c.before:>7.2f} {c.after:>7.2f} {100 * c.diff:>+7.1f}   "
                    f"{spread:<16} {p:>5}  {c.verdict}"
                )
            for label in ("won", "lost"):
                by_type = [(c.group, getattr(c, label)) for c in rows if c.group != OVERALL]
                listed = "; ".join(f"{group}: {', '.join(ids)}" for group, ids in by_type if ids)
                out.append(f"  {label} ({sum(len(ids) for _, ids in by_type)}): {listed or 'none'}")
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "questions": self.questions,
            "summaries": self.summaries,
            "notes": self.notes,
            "warnings": self.warnings,
            "changes": [
                {
                    "metric": c.metric,
                    "group": c.group,
                    "n": c.n,
                    "before": round(c.before, 4),
                    "after": round(c.after, 4),
                    "diff": round(c.diff, 4),
                    "interval": [round(v, 4) for v in c.interval] if c.interval else None,
                    "p": round(c.p, 4) if c.p is not None else None,
                    "verdict": c.verdict,
                    "won": list(c.won),
                    "lost": list(c.lost),
                }
                for c in self.changes
            ],
        }


def load_report(path: Path) -> dict[str, Any]:
    """A report saved with ``--json``.

    Raises:
        EvalFileError: the file is missing, isn't a report, or was saved before reports held
            what a comparison needs.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise EvalFileError(f"can't read {path}: {e.strerror}") from None
    except ValueError:
        raise EvalFileError(f"{path} is not valid JSON") from None
    rows = data.get("questions") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows or not all(isinstance(q, dict) for q in rows):
        raise EvalFileError(f"{path} is not a search evaluation report (save one with --json)")
    needed = {"id", "type", "sha256", "summaries", "semantic", "reranked", "passage_hit", "scores"}
    if "settings" not in data or not all(needed <= q.keys() for q in rows):
        raise EvalFileError(f"{path} is from an older version; re-run the evaluation to save a newer report")
    return dict(data)


def _by_id(report: dict[str, Any], summaries: bool) -> dict[str, dict[str, Any]]:
    return {q["id"]: q for q in report["questions"] if q["summaries"] == summaries}


def _change(metric: str, group: str, pairs: list[tuple[str, float, float]]) -> Change:
    diffs = [after - before for _, before, after in pairs]
    mean, low, high = paired_interval(diffs)
    return Change(
        metric,
        group,
        len(pairs),
        sum(b for _, b, _ in pairs) / len(pairs),
        sum(a for _, _, a in pairs) / len(pairs),
        mean,
        (low, high) if len(pairs) >= MIN_QUESTIONS else None,
        sign_flip_p(diffs) if len(pairs) >= MIN_QUESTIONS else None,
        tuple(qid for (qid, _, _), d in zip(pairs, diffs, strict=True) if d > EPSILON),
        tuple(qid for (qid, _, _), d in zip(pairs, diffs, strict=True) if d < -EPSILON),
    )


def _differences(before: dict[str, Any], after: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(notes, warnings) on what differed between the runs besides the results. A preparation
    setting is only a note: changing it is usually what is being tested."""
    notes, warnings = [], []
    if before.get("passages") != after.get("passages"):
        notes.append(f"passages in the index: {before.get('passages')} -> {after.get('passages')}")
    for key, label in (("posts", "posts in the index"), ("model", "embedding model")):
        if before.get(key) != after.get(key):
            warnings.append(f"{label} changed: {before.get(key)} -> {after.get(key)}")
    old, new = before["settings"], after["settings"]
    for name in sorted(old.keys() | new.keys()):
        if old.get(name) != new.get(name):
            line = f"search.{name} changed: {old.get(name)} -> {new.get(name)}"
            (notes if name in PREPARATION_SETTINGS else warnings).append(line)
    return notes, warnings


def compare_reports(before: dict[str, Any], after: dict[str, Any]) -> Comparison:
    """Compare the returned results of two reports (see ``load_report``), with summaries when
    both runs have that variant, otherwise passages only.

    Raises:
        EvalFileError: the reports asked different questions, or share no variant.
    """
    asked = [{q["id"]: q["sha256"] for q in report["questions"]} for report in (before, after)]
    if asked[0] != asked[1]:
        raise EvalFileError("these reports used different questions; run both on the same file")
    for summaries in (True, False):
        old, new = _by_id(before, summaries), _by_id(after, summaries)
        if old and new:
            break
    else:
        raise EvalFileError(
            "one report has only summaries and the other only passages; run both the same way"
        )
    if old.keys() != new.keys():
        raise EvalFileError("one of these reports is incomplete; run both on every question")
    out = Comparison(len(old), summaries)
    out.notes, out.warnings = _differences(before, after)
    for label, rows in (("before", old), ("after", new)):
        degraded = sum(1 for q in rows.values() if not q["semantic"] or not q["reranked"])
        if degraded:
            out.warnings.append(
                f"{degraded} searches in the {label} report ran without semantic search or re-ranking"
            )

    def scores(qid: str, metric: str) -> tuple[float, float] | None:
        if metric == PASSAGE_HIT:
            hits = old[qid]["passage_hit"], new[qid]["passage_hit"]
            return None if None in hits else (float(hits[0]), float(hits[1]))
        key = "recall_at_10" if metric == RECALL else "rr"
        return old[qid]["scores"][RETURNED][key], new[qid]["scores"][RETURNED][key]

    for metric in (RECALL, MRR, PASSAGE_HIT):
        for group in (OVERALL, *TYPES):
            ids = [qid for qid, q in old.items() if group in (OVERALL, q["type"])]
            pairs = [(qid, *pair) for qid in ids if (pair := scores(qid, metric)) is not None]
            if pairs:
                out.changes.append(_change(metric, group, pairs))
    return out


def run_comparison(before: Path, after: Path, json_path: Path | None = None) -> int:
    """Print the comparison of two saved reports (and save it as JSON); returns the exit code."""
    try:
        comparison = compare_reports(load_report(before), load_report(after))
    except EvalFileError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    print("\n".join(comparison.lines()))
    if json_path:
        json_path.write_text(json.dumps(comparison.to_dict(), indent=2), encoding="utf-8")
    return 0
