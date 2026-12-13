import hashlib
import itertools
import json
import os
import random
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from newsletter_archive.search import chunking
from newsletter_archive.search.chunking import (
    Chunk,
    chunk_sections,
    heading_path_matters,
    merge_small_sections,
)
from newsletter_archive.search.models import Section
from newsletter_archive.search.text import words
from newsletter_archive.search.versions import CHUNKER_VERSION, HEADING_PATH_VERSION

from .textgen import WORDS, paragraph, section_text

GOLDEN = Path(__file__).parent / "golden" / "chunks.json"
GOLDEN_PATHS = Path(__file__).parent / "golden" / "chunks-heading-path.json"


def _all_words(sections):
    return [w for s in merge_small_sections(sections) for w in words(s.text)]


def _new_words(chunks: list[Chunk]):
    return [w for c in chunks for w in words(c.text)[c.overlap_words :]]


# spec: search-indexing / Passages / Long section
def test_long_section_becomes_three_overlapping_passages():
    rng = random.Random(1)
    sec = Section("Big", section_text(rng, [50] * 14))  # 700 words, 10-word sentences
    chunks = chunk_sections([sec], 300, 50)
    assert len(chunks) == 3
    assert all(c.word_count <= 300 for c in chunks)
    assert chunks[0].overlap_words == 0 and all(0 < c.overlap_words <= 50 for c in chunks[1:])
    for prev, cur in itertools.pairwise(chunks):
        assert words(prev.text)[-cur.overlap_words :] == words(cur.text)[: cur.overlap_words]
    assert _new_words(chunks) == words(sec.text)


# spec: search-indexing / Passages / Tiny section
def test_tiny_section_merges_into_the_next():
    rng = random.Random(2)
    chunks = chunk_sections([Section("Intro", paragraph(rng, 12)), Section("Main", paragraph(rng, 200))])
    assert len(chunks) == 1 and chunks[0].heading == "Intro" and chunks[0].word_count == 212


def test_merge_rules():
    rng = random.Random(3)
    small, big = paragraph(rng, 10), paragraph(rng, 60)
    # trailing small section joins the previous one; untitled first section takes the next heading
    merged = merge_small_sections([Section("A", big), Section("B", small)])
    assert [s.heading for s in merged] == ["A"] and merged[0].text.endswith(small)
    assert merge_small_sections([Section(None, small), Section("B", big)])[0].heading == "B"
    assert merge_small_sections([Section("Only", small)]) == [Section("Only", small)]
    assert merge_small_sections([Section("Empty", "  "), Section("B", big)]) == [Section("B", big)]


# spec: search-indexing / Passages / Deterministic ids
def test_ids_are_sequential_and_deterministic():
    rng = random.Random(4)
    secs = [Section(f"H{i}", section_text(rng, [80, 120, 90])) for i in range(3)]
    first, second = chunk_sections(secs), chunk_sections(secs)
    assert first == second
    assert [c.n for c in first] == list(range(len(first)))


def test_very_long_sentence_is_split_by_words():
    rng = random.Random(5)
    sec = Section("Run-on", section_text(rng, [700], sentence_words=700))
    chunks = chunk_sections([sec], 300, 50)
    assert [c.word_count for c in chunks] == [300, 300, 100]
    assert all(c.overlap_words == 0 for c in chunks)  # no whole sentence fits as overlap


LIMIT = chunking.MAX_PASSAGE_CHARS


def test_token_guard_cuts_only_the_oversized_word():
    url = "https://example.com/" + "x" * 9000
    chunks = chunk_sections([Section("URL", " ".join(["word"] * 49) + " " + url)])
    assert [c.word_count for c in chunks] == [49, 1, 1]
    assert all(len(c.text) <= LIMIT for c in chunks)
    assert "".join(c.text for c in chunks[1:]) == url
    assert [c.n for c in chunks] == [0, 1, 2]


def test_token_guard_keeps_paragraph_breaks_and_packs_greedily():
    text = "para one " * 900 + "\n\n" + "para two " * 900
    parts = chunking._token_guard(text.strip())
    assert all(len(p) <= LIMIT for p in parts) and len(parts) == 3
    assert any("\n\n" in p for p in parts)
    assert chunking._token_guard("short") == ["short"]


def test_split_window_never_repeats_only_overlap():
    s1 = " ".join(["Alpha"] * 214) + " end."
    s2 = " ".join(["Beta"] * 44) + " end."
    url = "https://example.com/" + "x" * 9000
    chunks = chunk_sections([Section("B", f"{s1} {s2}\n\n{url} tail words here.")])
    assert all(c.overlap_words < c.word_count or c.overlap_words == 0 for c in chunks)
    assert all(c.overlap_words == 0 for c in chunks[1:])


def test_invalid_settings_rejected():
    for words_, overlap in ((0, 0), (100, 100), (100, -1)):
        with pytest.raises(ValueError, match="chunk_words"):
            chunk_sections([Section("A", "text")], words_, overlap)


_SECTION = st.builds(
    lambda heading, paras: Section(heading, "\n\n".join(paras)),
    st.one_of(st.none(), st.sampled_from(["Intro", "Why", "How"])),
    st.lists(
        st.lists(
            st.builds(
                lambda ws, end: " ".join([ws[0].capitalize(), *ws[1:]]) + end,
                st.lists(st.sampled_from(WORDS), min_size=1, max_size=60),
                st.sampled_from([".", "?", "!"]),
            ),
            min_size=1,
            max_size=8,
        ).map(" ".join),
        min_size=1,
        max_size=6,
    ),
)


@settings(max_examples=150, deadline=None)
@given(st.lists(_SECTION, max_size=6), st.integers(20, 300), st.data())
def test_chunking_properties(sections, chunk_words, data):
    overlap = data.draw(st.integers(0, chunk_words - 1))
    chunks = chunk_sections(sections, chunk_words, overlap)
    assert all(c.word_count <= chunk_words for c in chunks)
    assert all(c.overlap_words <= overlap for c in chunks)
    assert _new_words(chunks) == _all_words(sections)  # no word lost, none invented
    assert [c.n for c in chunks] == list(range(len(chunks)))
    assert chunk_sections(sections, chunk_words, overlap) == chunks


TRICKY = (
    "Ask Dr. Smith about it. We met the team at Acme Inc. Today we start. J. K. Rowling wrote "
    "a book, e.g. this one. Thanks for joining us. The answer is no. See No. 5 for details. "
    "Plan A. We moved on, i.e. quickly. Prices rose 2.5 percent in the U.S. Last year was hard."
)


def _golden_posts():
    rng = random.Random(20261101)
    posts = [
        [
            Section("Tricky", "\n\n".join([TRICKY] * 6)),
            Section("Link", "Read more at https://example.com/" + "y" * 8500 + " and then continue reading."),
        ]
    ]
    for p in range(4):
        secs = [Section(None, section_text(rng, [rng.randint(5, 40)]))]
        for h in range(rng.randint(2, 5)):
            sizes = [rng.randint(15, 160) for _ in range(rng.randint(1, 6))]
            secs.append(
                Section(f"Heading {p}.{h}", section_text(rng, sizes, sentence_words=rng.randint(4, 30)))
            )
        posts.append(secs)
    return posts


def _golden_snapshot():
    return [
        [
            [c.n, c.heading, c.word_count, c.overlap_words, hashlib.sha256(c.text.encode()).hexdigest()[:16]]
            for c in chunk_sections(secs)
        ]
        for secs in _golden_posts()
    ]


def test_golden_snapshot_matches_chunker_version():
    snapshot = {"chunker_version": CHUNKER_VERSION, "posts": _golden_snapshot()}
    if os.environ.get("UPDATE_GOLDEN") == "1":
        GOLDEN.write_text(json.dumps(snapshot, indent=1) + "\n", encoding="utf-8")
    stored = json.loads(GOLDEN.read_text(encoding="utf-8"))
    if stored["posts"] != snapshot["posts"]:
        assert stored["chunker_version"] != CHUNKER_VERSION, (
            "chunk output changed but CHUNKER_VERSION did not: bump it in search/versions.py, "
            "then regenerate with UPDATE_GOLDEN=1 pytest tests/search/test_chunking.py"
        )
        pytest.fail("CHUNKER_VERSION bumped: regenerate the golden file with UPDATE_GOLDEN=1")
    assert stored["chunker_version"] == CHUNKER_VERSION, "regenerate the golden file with UPDATE_GOLDEN=1"


# --- heading path (openspec improve-passage-preparation) ----------------------------------------


def _texts(sections, **kw):
    return [(s.heading, s.text) for s in merge_small_sections(sections, **kw)]


BIG = paragraph(random.Random(7), 60)


def test_an_untitled_section_keeps_no_heading_when_a_short_one_joins_its_end():
    sections = [Section(None, BIG), Section("B", "Short end.")]
    assert _texts(sections) == [(None, f"{BIG}\n\nShort end.")]
    assert _texts(sections, heading_path=True) == [(None, f"{BIG}\n\nB\n\nShort end.")]


# spec: search-indexing / Passages / Merged heading kept
def test_a_merged_heading_stays_in_the_text():
    sections = [Section("Agendas", "Short one."), Section("Notes", BIG), Section("End", "Short end.")]
    assert _texts(sections) == [("Agendas", f"Short one.\n\n{BIG}\n\nShort end.")]
    assert _texts(sections, heading_path=True) == [
        ("Agendas", f"Short one.\n\nNotes\n\n{BIG}\n\nEnd\n\nShort end.")
    ]
    [chunk] = chunk_sections(sections, heading_path=True)
    assert chunk.heading == "Agendas" and chunk.path == ("Agendas",)
    assert chunk.word_count == 2 + 1 + 60 + 1 + 2  # the heading lines count towards the limit


@pytest.mark.parametrize(
    ("first", "second", "line"),
    [
        (("Pay", "Bonuses"), ("Pay", "Equity"), "Equity"),
        (("Pay", "Bonuses"), ("Hiring", "Loops"), "Hiring > Loops"),
        (("Pay",), ("Pay", "Bonuses"), "Bonuses"),
        (("Pay",), ("Pay",), None),  # the same heading twice: nothing to add
    ],
)
def test_the_line_leaves_out_what_the_path_already_says(first, second, line):
    a, b = Section(first[-1], "Short one.", first[:-1]), Section(second[-1], BIG, second[:-1])
    [merged] = merge_small_sections([a, b], heading_path=True)
    assert merged.path == first
    assert merged.text == "\n\n".join(p for p in ("Short one.", line, BIG) if p)


def test_later_passages_carry_the_section_they_start_in():
    rng = random.Random(11)
    long = section_text(rng, [75] * 10)
    sections = [
        Section("Bonuses", "Short one.", ("Pay",)),
        Section("Loops", long, ("Hiring",)),
        Section("End", "Short end."),
    ]
    chunks = chunk_sections(sections, heading_path=True)
    assert len(chunks) == 3 and {c.heading for c in chunks} == {"Bonuses"}  # shown as before
    assert [c.path for c in chunks] == [("Pay", "Bonuses"), ("Hiring", "Loops"), ("Hiring", "Loops")]
    assert "Hiring > Loops" in chunks[0].text and "Hiring > Loops" not in chunks[1].text
    assert chunks[2].text.endswith("End\n\nShort end.")


def test_an_oversized_window_gives_each_part_its_own_path():
    links = " ".join("https://example.com/" + "x" * 380 for _ in range(18))  # short in words only
    long = paragraph(random.Random(12), 250)
    sections = [Section("Links", links), Section("Loops", long, ("Hiring",))]
    chunks = chunk_sections(sections, heading_path=True)
    assert len(chunks) > 1 and all(len(c.text) <= LIMIT for c in chunks)
    assert chunks[0].path == ("Links",) and chunks[-1].text.endswith(long.split()[-1])
    for c in chunks:
        starts_in_links = c.text.startswith("https://")
        assert c.path == (("Links",) if starts_in_links else ("Hiring", "Loops"))


def test_repeated_headings_are_all_kept():
    sections = [Section(h, f"Text {i}.") for i, h in enumerate(["Q", "A", "Q", "A"])]
    assert _texts(sections, heading_path=True) == [
        ("Q", "Text 0.\n\nA\n\nText 1.\n\nQ\n\nText 2.\n\nA\n\nText 3.")
    ]
    back_up = [Section("Bonuses", "One.", ("Pay",)), Section("Pay", "Two.")]
    assert _texts(back_up, heading_path=True) == [("Bonuses", "One.\n\nPay\n\nTwo.")]


def test_an_untitled_intro_takes_the_next_heading_and_its_path():
    sections = [Section(None, "Short."), Section("Agendas", BIG, ("Running meetings",))]
    [chunk] = chunk_sections(sections, heading_path=True)
    assert chunk.path == ("Running meetings", "Agendas") and chunk.text == f"Short.\n\n{BIG}"
    assert chunk_sections(sections)[0].path == ()


def test_when_the_heading_path_matters():
    plain = [Section(None, BIG), Section("A", BIG), Section("B", BIG)]
    assert not heading_path_matters(plain)
    assert heading_path_matters([*plain, Section("C", BIG, ("B",))])
    assert heading_path_matters([*plain, Section("C", "Short end.")])
    assert not heading_path_matters([Section(None, "Short."), Section("A", BIG)])


@settings(max_examples=100, deadline=None)
@given(st.lists(_SECTION, max_size=6), st.integers(20, 300))
def test_heading_path_only_adds_heading_lines(sections, chunk_words):
    plain = merge_small_sections(sections)
    full = merge_small_sections(sections, heading_path=True)
    assert [s.heading for s in plain] == [s.heading for s in full]  # the same sections merge
    for a, b in zip(plain, full, strict=True):
        added = [p for p in b.text.split("\n\n") if p in ("Intro", "Why", "How")]
        assert len(words(b.text)) == len(words(a.text)) + len(added)
    chunks = chunk_sections(sections, chunk_words, 0, heading_path=True)
    assert all(c.word_count <= chunk_words for c in chunks)
    assert _new_words(chunks) == [w for s in full for w in words(s.text)]


def test_golden_snapshot_with_the_heading_path():
    def nested(secs):
        return [Section(s.heading, s.text, ("Top",) if i % 2 else ()) for i, s in enumerate(secs)]

    posts = [
        [
            [c.n, list(c.path), c.word_count, hashlib.sha256(c.text.encode()).hexdigest()[:16]]
            for c in chunk_sections(nested(secs), heading_path=True)
        ]
        for secs in _golden_posts()
    ]
    snapshot = {"versions": [CHUNKER_VERSION, HEADING_PATH_VERSION], "posts": posts}
    if os.environ.get("UPDATE_GOLDEN") == "1":
        GOLDEN_PATHS.write_text(json.dumps(snapshot, indent=1) + "\n", encoding="utf-8")
    assert json.loads(GOLDEN_PATHS.read_text(encoding="utf-8")) == snapshot, (
        "heading-path output changed: bump HEADING_PATH_VERSION in search/versions.py, then "
        "regenerate with UPDATE_GOLDEN=1 pytest tests/search/test_chunking.py"
    )
