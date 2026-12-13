"""From post records to passages (no database)."""

from __future__ import annotations

from dataclasses import replace

from newsletter_archive.config import SearchConfig
from newsletter_archive.search.chunking import chunk_sections
from newsletter_archive.search.embeddings import check_input, passage_input
from newsletter_archive.search.models import Post, Section
from newsletter_archive.search.prepare import (
    boilerplate_by_source,
    fit_path,
    matching_sections,
    split_passages,
)
from newsletter_archive.search.text import MAX_PASSAGE_CHARS

from .archive import INTRO, record


def posts(source, n, start=0):
    out = {}
    for i in range(start, start + n):
        r = record(f"p{i}", i)
        out[f"{source}/p{i}"] = replace(Post.from_record(r), id=f"{source}/p{i}", source=source)
    return out


def test_boilerplate_is_found_per_newsletter():
    search = SearchConfig(boilerplate_min_posts=5)
    found = boilerplate_by_source({**posts("one", 5), **posts("two", 4, start=10)}, search)
    assert found["one"].is_boilerplate(INTRO) and not found["two"].is_boilerplate(INTRO)


def test_cleaning_keeps_the_parent_headings():
    group = {
        pid: replace(p, sections=tuple(replace(s, parents=("Above",)) for s in p.sections))
        for pid, p in posts("one", 5).items()
    }
    cleaned = boilerplate_by_source(group, SearchConfig())["one"].clean(group["one/p0"].sections)
    assert cleaned.removed_paragraphs == 1
    assert {s.parents for s in cleaned.sections} == {("Above",)}


def test_passages_use_the_configured_sizes():
    [post] = posts("one", 1).values()
    search = SearchConfig(chunk_words=80, chunk_overlap_words=10)
    assert split_passages(post.sections, search) == chunk_sections(list(post.sections), 80, 10)


# openspec improve-passage-preparation: Skipped sections
def test_sections_under_a_listed_heading_are_matched():
    sections = [
        Section(None, "Intro."),
        Section("TIMESTAMPS:", "00:00 Start."),
        Section("How to check references", "Call them."),
        Section("Réferences", "A book."),
        Section("Papers", "A paper.", ("Closing", "References")),
        Section("References in talks", "Cite them."),
    ]
    assert matching_sections(sections, ("Timestamps", "references")) == (1, 3, 4)
    assert matching_sections(sections, ()) == ()


# spec: Heading paths (a path too long for the embedding input)
def test_a_long_path_loses_its_outermost_headings_first():
    assert fit_path("Title", ("Running meetings", "Agendas"), "Text.") == "Running meetings > Agendas"
    assert fit_path("Title", (), "Text.") == ""
    long = ("a" * 600, "b" * 600, "c" * 300)
    assert fit_path("Title", long, "Text.") == f"{'b' * 600} > {'c' * 300}"
    assert fit_path("Title", ("a" * 10, "b" * 2000), "Text.") == "b" * 975  # cut only as a last resort
    assert fit_path("t" * 2000, ("a",), "Text.") == ""
    for title in ("Title", "t" * 900):
        body = "x" * MAX_PASSAGE_CHARS
        check_input(passage_input(title, fit_path(title, long, body), body))


def test_a_very_long_passage_keeps_only_its_own_heading():
    """Its embedding input is the same as without paths, so switching them on can't push it over
    the local model's token limit."""
    path = ("Running meetings", "Agendas")
    assert fit_path("Title", path, "x" * 4001) == "Agendas"
    assert fit_path("Title", path, "x" * 4000) == "Running meetings > Agendas"
