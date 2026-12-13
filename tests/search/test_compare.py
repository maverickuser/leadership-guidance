"""Before/after comparison of two saved evaluation reports (no database)."""

from __future__ import annotations

import copy
import json

import pytest

from newsletter_archive.search.compare import (
    Change,
    compare_reports,
    load_report,
    paired_interval,
    run_comparison,
    sign_flip_p,
)
from newsletter_archive.search.evaluate import RETURNED, EvalFileError, Outcome, Question, Report


def report(
    scores, *, qtype="local", summaries=(True,), hits=None, reranked=True, posts=10, settings=None, text="q"
):
    """One question per (recall, rr) score, as saved with --json."""
    outcomes = [
        Outcome(
            Question(f"q{i}", qtype, f"{text} {i}", ("main/p",), "a quote" if hits else None),
            s,
            1.0,
            True,
            reranked,
            {RETURNED: score},
            (),
            passage_hit=hits[i] if hits else None,
        )
        for s in summaries
        for i, score in enumerate(scores)
    ]
    r = Report(
        outcomes, generation=1, model="m", posts=posts, passages=5, settings=settings or {"candidates": 100}
    )
    return json.loads(json.dumps(r.to_dict()))


def change(comparison, metric, group="overall") -> Change:
    return next(c for c in comparison.changes if (c.metric, c.group) == (metric, group))


def test_interval_is_repeatable_and_holds_the_mean():
    diffs = [1.0, 0.0, 0.0, -1.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0]
    mean, low, high = paired_interval(diffs)
    assert (mean, low, high) == paired_interval(diffs)
    assert mean == pytest.approx(0.3) and low < mean < high


def test_interval_edge_cases():
    assert paired_interval([0.0] * 20) == (0.0, 0.0, 0.0)
    assert paired_interval([0.5]) == (0.5, 0.5, 0.5)
    with pytest.raises(ValueError, match="no differences"):
        paired_interval([])


def test_sign_flip_matches_the_exact_chance():
    assert sign_flip_p([1.0] * 4 + [0.0] * 116) == pytest.approx(2 / 2**4, abs=0.01)
    assert sign_flip_p([-1.0] * 6) == pytest.approx(2 / 2**6, abs=0.005)
    assert sign_flip_p([0.0] * 10) == 1.0 and sign_flip_p([1.0, -1.0]) == 1.0


@pytest.mark.parametrize("n", [10, 36, 120, 191])
def test_a_few_changed_questions_are_not_a_verdict(n):
    before = report([(0.0, 0.0)] * n)
    four = change(compare_reports(before, report([(1.0, 1.0)] * 4 + [(0.0, 0.0)] * (n - 4))), "recall@10")
    assert four.interval[0] > 0 and four.verdict == "no clear change"  # the interval alone would say better
    eight = change(compare_reports(before, report([(1.0, 1.0)] * 8 + [(0.0, 0.0)] * (n - 8))), "recall@10")
    assert eight.verdict == "better"


def test_clear_gain_lists_the_questions_won():
    before = report([(0.0, 0.0)] * 15 + [(1.0, 1.0)] * 5)
    after = report([(1.0, 1.0)] * 20)
    c = compare_reports(before, after)
    recall = change(c, "recall@10")
    assert recall.verdict == "better" and recall.n == 20 and recall.diff == pytest.approx(0.75)
    assert recall.interval[0] > 0 and recall.won == tuple(f"q{i}" for i in range(15)) and recall.lost == ()
    assert change(compare_reports(after, before), "MRR").verdict == "worse"
    text = "\n".join(c.lines())
    assert "20 questions, returned results, with summaries" in text
    assert (
        "+75.0" in text
        and "better" in text
        and "won (15): local: q0, q1" in text
        and "lost (0): none" in text
    )


def test_too_close_to_call():
    before = report([(1.0, 1.0), (0.0, 0.0)] * 10)
    after = report([(0.0, 0.0), (1.0, 1.0), (1.0, 1.0), (0.0, 0.0)] * 5)
    recall = change(compare_reports(before, after), "recall@10")
    assert recall.interval[0] < 0 < recall.interval[1] and recall.verdict == "no clear change"
    assert len(recall.won) == len(recall.lost) == 5


def test_identical_reports_have_no_clear_change():
    same = report([(0.5, 1 / 3)] * 12)
    c = compare_reports(same, same)
    assert {x.verdict for x in c.changes} == {"no clear change"} and c.notes == c.warnings == []


def test_small_groups_get_no_interval_or_verdict():
    c = compare_reports(report([(0.0, 0.0)] * 9), report([(1.0, 1.0)] * 9))
    recall = change(c, "recall@10")
    assert recall.interval is None and recall.verdict == "too few questions to say" and len(recall.won) == 9
    assert "too few questions to say" in "\n".join(c.lines())
    assert c.to_dict()["changes"][0]["interval"] is None


def test_passage_hits_are_compared_only_for_questions_with_a_quote():
    scores = [(1.0, 1.0)] * 12
    c = compare_reports(report(scores, hits=[False] * 12), report(scores, hits=[True] * 11 + [False]))
    hit = change(c, "passage hit@10")
    assert (hit.before, hit.after) == (0.0, pytest.approx(11 / 12)) and hit.verdict == "better"
    assert change(c, "recall@10").verdict == "no clear change"
    assert not [x for x in compare_reports(report(scores), report(scores)).changes if "hit" in x.metric]


def test_groups_by_question_type():
    before, after = report([(0.0, 0.0)] * 10), report([(1.0, 1.0)] * 10)
    for r in (before, after):
        r["questions"][0]["type"] = "global"
    c = compare_reports(before, after)
    assert change(c, "recall@10", "local").n == 9 and change(c, "recall@10", "global").n == 1
    assert "global: q0" in "\n".join(c.lines())


def test_different_questions_are_refused():
    base = [(1.0, 1.0)] * 3
    for other in (report(base, text="other"), report(base[:2]), report(base, hits=[True] * 3)):
        with pytest.raises(EvalFileError, match="different questions; run both on the same file"):
            compare_reports(report(base), other)


def test_an_edited_expected_list_is_a_different_question():
    a = Question("a", "local", "q", ("main/x", "main/y"))
    assert a.sha256() == Question("a", "local", "q", ("main/y", "main/x")).sha256()  # order is free
    assert a.sha256() != Question("a", "local", "q", ("main/x",)).sha256()


def test_variants():
    scores = [(1.0, 1.0)] * 3
    both, summaries, passages = (report(scores, summaries=v) for v in ((True, False), (True,), (False,)))
    assert compare_reports(both, summaries).summaries is True
    assert compare_reports(both, passages).summaries is False
    with pytest.raises(EvalFileError, match="run both the same way"):
        compare_reports(summaries, passages)
    partial = copy.deepcopy(both)
    del partial["questions"][0]  # q0 is still there without summaries
    with pytest.raises(EvalFileError, match="incomplete"):
        compare_reports(both, partial)


def test_differences_between_the_runs_are_named():
    scores = [(1.0, 1.0)] * 3
    before = report(scores, settings={"candidates": 50, "chunk_words": 300})
    after = report(scores, settings={"candidates": 100, "chunk_words": 400}, posts=12, reranked=False)
    after["passages"], after["model"] = 9, "n"
    c = compare_reports(before, after)
    assert c.notes == ["passages in the index: 5 -> 9", "search.chunk_words changed: 300 -> 400"]
    assert c.warnings == [
        "posts in the index changed: 10 -> 12",
        "embedding model changed: m -> n",
        "search.candidates changed: 50 -> 100",
        "3 searches in the after report ran without semantic search or re-ranking",
    ]
    text = "\n".join(c.lines())
    assert "note: search.chunk_words" in text and "warning: search.candidates" in text


@pytest.mark.parametrize(
    "content, message",
    [
        (None, "can't read"),
        ("{", "not valid JSON"),
        ("[]", "not a search evaluation report"),
        ('{"questions": []}', "not a search evaluation report"),
        ('{"questions": [{"id": "a", "scores": {}}]}', "re-run the evaluation to save a newer report"),
    ],
)
def test_unusable_reports(tmp_path, capsys, content, message):
    path = tmp_path / "r.json"
    if content is not None:
        path.write_text(content)
    with pytest.raises(EvalFileError, match=message):
        load_report(path)
    assert run_comparison(path, path) == 1 and message in capsys.readouterr().err


def test_run_comparison_prints_and_saves(tmp_path, capsys):
    before, after, out = (tmp_path / n for n in ("a.json", "b.json", "out.json"))
    before.write_text(json.dumps(report([(0.0, 0.0)] * 10)))
    after.write_text(json.dumps(report([(1.0, 0.5)] * 10)))
    assert run_comparison(before, after) == 0 and not out.exists()
    assert run_comparison(before, after, out) == 0
    assert "recall@10" in capsys.readouterr().out
    saved = json.loads(out.read_text())
    assert saved["questions"] == 10 and saved["changes"][0]["verdict"] == "better"
