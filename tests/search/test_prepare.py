"""From post records to passages (no database)."""

from __future__ import annotations

from dataclasses import replace

from newsletter_archive.config import SearchConfig
from newsletter_archive.search.chunking import chunk_sections
from newsletter_archive.search.models import Post
from newsletter_archive.search.prepare import boilerplate_by_source, split_passages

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
