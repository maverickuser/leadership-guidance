"""Data quality report: every planted defect is found, and nothing else is touched. Filler text only."""

from __future__ import annotations

import importlib.util
import json
from dataclasses import replace
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from newsletter_archive.models import Manifest, ManifestEntry
from newsletter_archive.platforms import get_platform
from newsletter_archive.search import db, quality
from newsletter_archive.search.chunking import Chunk
from newsletter_archive.search.models import Post, Section
from newsletter_archive.search.planner import Prepared
from newsletter_archive.search.quality import (
    METRICS,
    QualityError,
    check_headings,
    joined_words,
    load_report,
    measure,
    read_page,
    read_skip_file,
    run,
)
from newsletter_archive.search.rerank import RerankerUnavailableError, document_text, pair_counter
from newsletter_archive.store import load_manifest, run_extract, save_manifest, write_text_atomic

BASE = "https://www.example.com"
PARA = " ".join(f"filler{i}" for i in range(60))


def article(html: str):
    return BeautifulSoup(f"<section>{html}</section>", "lxml").section


def page(title: str, body: str, subtitle: str = "") -> str:
    excerpt = f'<p class="gh-article-excerpt">{subtitle}</p>' if subtitle else ""
    return (
        f'<html><head><meta property="og:title" content="{title}"><meta name="author" content="A">'
        '<meta property="article:published_time" content="2024-01-02T00:00:00Z"></head><body>'
        f'{excerpt}<article class="gh-article"><section class="gh-content">{body}</section></article>'
        "</body></html>"
    )


PAGES = {
    "clean": page("Clean", f"<h2>One</h2><p>{PARA}</p><h2>Two</h2><p>{PARA}</p>"),
    "nested": page(
        "Nested",
        f"<h2>Running meetings</h2><h3>Agendas</h3><p>{PARA}</p><h3>Notes</h3><p>Short one.</p>"
        f"<h2>Timestamps</h2><p>{PARA}</p>",
        subtitle="A subtitle",
    ),
}


@pytest.fixture
def archive(cfg):
    source = cfg.only_source()
    manifest = Manifest()
    for slug, html in PAGES.items():
        manifest.entries[slug] = ManifestEntry(url=f"{BASE}/{slug}", slug=slug, status="fetched")
        write_text_atomic(source.raw_dir / f"{slug}.html", html)
    assert run_extract(cfg, manifest).failed == 0
    return cfg


def with_search(cfg, **settings):
    return replace(cfg, search=replace(cfg.search, **settings))


def edit(cfg, slug, change):
    path = Path(cfg.only_source().post_path(slug))
    record = json.loads(path.read_text())
    change(record)
    path.write_text(json.dumps(record))


# -- pieces --------------------------------------------------------------------------------------


def test_the_page_keeps_blocks_apart_and_inline_tags_together():
    found = read_page(
        article("<p>One ends.<br>Two re<b>write</b>s.</p><ul><li>Parent<ul><li>Child</li></ul></li></ul>")
    )
    assert found.words == ("One", "ends.", "Two", "rewrites.", "Parent", "Child")


def test_the_page_outline():
    found = read_page(article("<h2>A</h2><h3> </h3><h3>B<br>b</h3><p>x</p><h2>C</h2>"))
    assert [(h.heading, h.parents) for h in found.headings] == [("A", ()), ("B b", ("A",)), ("C", ())]


def test_reading_the_page_leaves_it_unchanged():
    body = article("<p>One<br>two</p>")
    before = str(body)
    read_page(body)
    assert str(body) == before


def test_joined_words():
    ref = ["one", "ends.", "Two", "starts", "here", "Two"]
    assert joined_words(["one", "ends.Two", "ends.Two", "startshereTwo"], ref) == 3
    assert joined_words(["onestarts", "unknown"], ref) == 0  # not neighbours; not on the page
    assert joined_words(ref, ref) == 0


def test_headings_are_looked_for_in_headings_paths_and_heading_lines():
    body = read_page(article("<h2>Top</h2><h3>Own</h3><h3>Line</h3><h2>Far</h2><h3>Deep</h3><h2>Gone</h2>"))
    chunks = [Chunk(0, "Own", "Text.\n\nLine\n\nMore.\n\nFar > Deep\n\nEnd of it.", 9, path=("Top", "Own"))]
    assert check_headings(body, chunks, ()) == (1, 0)  # only "Gone"
    assert check_headings(body, chunks, ("gone!",)) == (0, 0)
    assert check_headings(body, chunks, (), boilerplate={"Gone"}) == (0, 0)
    plain = [replace(chunks[0], path=())]
    assert check_headings(body, plain, ()) == (2, 1)  # "Top" is lost too, and "Own" has no parent


def test_a_heading_mentioned_in_a_sentence_is_still_lost():
    body = read_page(article("<h2>Agendas</h2><h2>Other</h2>"))
    assert check_headings(body, [Chunk(0, "Other", "We like agendas a lot.", 5)], ()) == (1, 0)


def test_a_heading_that_is_also_used_at_the_top_is_not_called_nested():
    body = read_page(article("<h2>A</h2><h3>Example</h3><h2>Example</h2>"))
    assert check_headings(body, [Chunk(0, "Example", "Text.", 1)], ())[1] == 0


def test_article_body_of_each_platform():
    ghost = get_platform("ghost").article_body(PAGES["clean"], ())
    assert ghost is not None and ghost.find("h2").get_text() == "One"
    assert get_platform("ghost").article_body("<p>no article</p>", ()) is None
    html = '<div class="available-content"><div class="body markup"><p>Hi</p><button>x</button></div></div>'
    substack = get_platform("substack").article_body(html, ())
    assert substack is not None and substack.get_text() == "Hi"
    assert get_platform("substack").article_body("<p>no article</p>", ()) is None


# -- the whole report ----------------------------------------------------------------------------


def test_planted_defects_are_found(archive):
    edit(archive, "clean", lambda r: r["sections"][0].update(text=PARA.replace("filler1 ", "filler1", 1)))
    report = measure(archive, ("Timestamps",), workers=1)
    assert report.posts == {"main": 2} and report.not_checked == []
    assert report.counts == {
        "joined_words": {"main/clean": 1},
        "lost_headings": {"main/nested": 2},  # "Running meetings", and "Notes" merged away
        "no_path": {"main/nested": 2},  # "Agendas" and "Notes"
        "skip_list": {"main/nested": 1},
        "hidden_subtitle": {"main/nested": 1},
    }


def test_the_settings_clear_the_counts(archive):
    on = with_search(archive, heading_path=True, skip_headings=("Timestamps",), index_subtitle=True)
    report = measure(on, workers=1)
    assert report.counts == {m: {} for m in METRICS if m != "cut_short"}
    assert report.passages["main"] == measure(archive, workers=1).passages["main"] - 1


def test_passages_cut_short_use_the_question_and_the_shown_text(archive):
    seen = []

    def count(pairs):
        seen.extend(pairs)
        return [len(p.split()) for p in pairs]

    report = measure(archive, count_tokens=(count, 60), workers=1)
    assert len(seen) == sum(report.passages.values())
    assert any(document_text("Clean", "One", PARA) in p for p in seen)
    assert set(report.counts["cut_short"]) == {"main/clean", "main/nested"}
    assert measure(archive, count_tokens=(count, 10_000), workers=1).counts["cut_short"] == {}


def test_unreadable_pages_and_files_are_listed_not_fatal(archive):
    source = archive.only_source()
    source.raw_path("clean").unlink()
    Path(source.post_path("nested")).write_text("{")
    report = measure(archive, workers=1)
    assert sorted(report.not_checked) == ["main/clean", "main/nested"]
    assert "Not checked against their page: " in "\n".join(report.lines())


def test_worker_processes_give_the_same_report(archive):
    assert measure(archive, workers=2).to_dict() == measure(archive, workers=1).to_dict()


def test_no_posts_is_an_error(cfg, capsys):
    with pytest.raises(QualityError, match="run `archive extract` first"):
        measure(cfg, workers=1)
    assert run(cfg, tokenizer=False, workers=1) == 1 and "archive extract" in capsys.readouterr().err


# spec: Data quality report / No side effects
def test_it_changes_nothing_and_opens_no_connection(archive, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a connection was opened")

    monkeypatch.setattr(db, "connect", refuse)
    monkeypatch.setattr("socket.socket.connect", refuse)
    files = {p: p.read_bytes() for p in archive.output_dir.rglob("*") if p.is_file()}
    assert run(archive, tokenizer=False, workers=1) == 0
    assert {p: p.read_bytes() for p in archive.output_dir.rglob("*") if p.is_file()} == files


# spec: Data quality report / Before and after
def test_before_and_after_with_no_post_text(archive, tmp_path, capsys):
    before, after = tmp_path / "before.json", tmp_path / "after.json"
    skip = tmp_path / "skip.txt"
    skip.write_text("Timestamps\n\n---\n")
    assert read_skip_file(skip) == ("Timestamps",)
    assert run(archive, json_path=before, skip_file=skip, tokenizer=False, workers=1) == 0
    on = with_search(archive, heading_path=True, skip_headings=("Timestamps",), index_subtitle=True)
    capsys.readouterr()
    assert run(on, json_path=after, before_path=before, tokenizer=False, workers=1) == 0
    out = capsys.readouterr().out
    assert "Data quality (before -> after)" in out
    assert "headings missing from the index            2 in 1 posts -> 0 in 0 posts" in out
    assert "passages the re-ranker cuts short          not measured -> not measured" in out
    assert load_report(after).counts["lost_headings"] == {}
    for text in (out, before.read_text(), after.read_text()):
        assert "filler" not in text and "Running meetings" not in text and "A subtitle" not in text


def test_each_newsletter_gets_its_own_table():
    report = quality.QualityReport(
        {"a": 1, "b": 2},
        {"a": 3, "b": 4},
        {"joined_words": {"a/x": 5, "b/y": 1}},
        {"a": 1, "b": 2},
        [],
        ["a note"],
    )
    text = "\n".join(report.lines())
    assert "all: 3 posts, 7 passages" in text and "a: 1 posts, 3 passages" in text
    assert "joined words                               6 in 2 posts" in text and "note: a note" in text


def test_bad_input_files(archive, tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    assert run(archive, before_path=bad, tokenizer=False, workers=1) == 1
    assert "is not a saved data quality report" in capsys.readouterr().err
    assert run(archive, skip_file=tmp_path / "none.txt", tokenizer=False, workers=1) == 1
    assert "can't read" in capsys.readouterr().err


def test_a_missing_tokenizer_is_a_note(archive, monkeypatch, capsys):
    def unavailable(*args):
        raise RerankerUnavailableError("the re-ranker model isn't downloaded")

    monkeypatch.setattr(quality, "pair_counter", unavailable)
    assert run(archive, workers=1) == 0
    assert "note: passages cut short weren't measured: the re-ranker model isn't" in capsys.readouterr().out


def test_the_script_runs(archive, monkeypatch, capsys):
    path = Path(__file__).resolve().parents[2] / "scripts" / "data_quality.py"
    spec = importlib.util.spec_from_file_location("data_quality", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setattr("sys.argv", ["data_quality.py", "--config", "missing.yaml"])
    assert script.main() == 1 and "Error" in capsys.readouterr().err
    monkeypatch.setattr(script, "load_config", lambda *a: archive)
    monkeypatch.setattr("sys.argv", ["data_quality.py", "--no-tokenizer"])
    assert script.main() == 0 and "Data quality" in capsys.readouterr().out


def test_pair_counter_needs_the_downloaded_model(tmp_path):
    with pytest.raises(RerankerUnavailableError, match="isn't downloaded"):
        pair_counter("Qwen/Qwen3-Reranker-0.6B", tmp_path)


# -- cases from review ---------------------------------------------------------------------------


def add_post(cfg, slug, html):
    source = cfg.only_source()
    manifest = load_manifest(source.manifest_path)
    manifest.entries[slug] = ManifestEntry(url=f"{BASE}/{slug}", slug=slug, status="fetched")
    write_text_atomic(source.raw_dir / f"{slug}.html", html)
    assert run_extract(cfg, manifest).failed == 0
    return f"main/{slug}"


def test_a_merged_passage_is_judged_by_the_section_it_starts_in(archive):
    long = ". ".join(" ".join(["Filler", *["word"] * 9]) for _ in range(60))
    pid = add_post(
        archive, "merged", page("M", f"<h2>A</h2><h3>B</h3><p>Two words.</p><h2>C</h2><p>{long}.</p>")
    )
    report = measure(with_search(archive, heading_path=True), workers=1)
    assert pid not in report.counts["no_path"] and pid not in report.counts["lost_headings"]


def test_a_parent_of_boilerplate_only_is_not_lost():
    post = Post("main/x", "X", BASE, "ok", (Section("Links", "footer", ("About",)), Section("One", "Text.")))
    kept = Prepared(post, [post.sections[1]], "")
    assert quality._emptied(post, kept) == {"About", "Links"}


def test_joined_words_in_a_heading_without_its_own_section(archive):
    pid = add_post(archive, "brk", page("B", f"<h2>Running meetings</h2><h3>Agendas</h3><p>{PARA}</p>"))
    edit(archive, "brk", lambda r: r["sections"][0].update(parents=["Runningmeetings"]))
    assert measure(archive, workers=1).counts["joined_words"] == {pid: 1}


def test_old_files_and_kept_posts_are_noted(archive):
    edit(archive, "nested", lambda r: [s.pop("parents") for s in r["sections"]])
    source = archive.only_source()
    manifest = load_manifest(source.manifest_path)
    manifest.entries["clean"].status = "failed"
    save_manifest(manifest, source.manifest_path)
    notes = "\n".join(measure(archive, ("x",), workers=1).notes)
    assert "1 posts have no parent headings yet" in notes
    assert "not counted, though still in the index: main/clean" in notes


def test_a_fully_listed_post_still_shows_its_lost_headings(archive):
    body = f"<h2>Links</h2><p>Short one.</p><h2>References</h2><p>{PARA}</p>"
    pid = add_post(archive, "listed", page("L", body))
    on = with_search(archive, skip_headings=("Links", "References"))
    assert measure(on, workers=1).counts["lost_headings"][pid] == 1


def test_a_heading_holding_the_path_separator_is_found():
    body = read_page(article("<h2>P</h2><h3>Good &gt; Great</h3>"))
    assert check_headings(body, [Chunk(0, "P", "Intro.\n\nP > Good > Great\n\nText.", 6)], ())[0] == 0


def test_a_page_that_breaks_the_parser_is_listed(archive, monkeypatch):
    def broken(article):
        raise RecursionError("too deep")

    monkeypatch.setattr(quality, "read_page", broken)
    assert sorted(measure(archive, workers=1).not_checked) == ["main/clean", "main/nested"]


def test_a_bad_json_path_is_reported_before_measuring(archive, tmp_path, monkeypatch, capsys):
    assert run(archive, json_path=tmp_path, tokenizer=False, workers=1) == 1  # a folder
    assert "can't write" in capsys.readouterr().err
    monkeypatch.setattr(quality, "measure", lambda *a: pytest.fail("measured first"))
    assert run(archive, json_path=tmp_path / "none" / "q.json", tokenizer=False, workers=1) == 1
    assert "create it first" in capsys.readouterr().err


def test_unread_pages_are_not_measured_rather_than_zero(archive, monkeypatch):
    before = measure(archive, ("x",), workers=1)
    assert before.checked == {"main": 2}

    def broken(article):
        raise RecursionError("too deep")

    monkeypatch.setattr(quality, "read_page", broken)
    after = measure(archive, ("x",), workers=1)
    out = "\n".join(after.lines(before))
    assert after.total("joined_words") is None and after.total("hidden_subtitle") is not None
    assert "0 in 0 posts -> not measured" in out and "either run couldn't check" in out


def test_a_comparison_leaves_out_posts_only_one_run_could_check():
    before = quality.QualityReport({"m": 2}, {"m": 2}, {"joined_words": {"m/a": 5, "m/b": 1}}, {"m": 2})
    after = quality.QualityReport({"m": 2}, {"m": 2}, {"joined_words": {"m/b": 1}}, {"m": 1}, ["m/a"])
    [line] = [x for x in after.lines(before) if "joined words   " in x]
    assert line.endswith("1 in 1 posts -> 1 in 1 posts")


def test_without_a_skip_list_it_is_not_measured(archive):
    report = measure(archive, workers=1)
    assert report.total("skip_list") is None and any("no skip list" in n for n in report.notes)


def test_a_listed_heading_without_text_is_not_lost(archive):
    pid = add_post(archive, "empty", page("E", f"<h2>One</h2><p>{PARA}</p><h2>Links</h2>"))
    assert measure(archive, workers=1).counts["lost_headings"][pid] == 1
    on = with_search(archive, skip_headings=("Links",))
    assert pid not in measure(on, workers=1).counts["lost_headings"]
