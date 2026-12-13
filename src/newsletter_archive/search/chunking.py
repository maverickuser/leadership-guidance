"""Split a cleaned post into passages for search (pure; no I/O).

1. Sections under ``MIN_SECTION_WORDS`` are merged into the next section (or the previous
   one when last). The merged passage keeps the first section's heading. With
   ``heading_path`` on, a later section's own heading stays as a line in front of its text, and
   each passage carries the path of the section it starts in.
2. Each section is packed greedily into windows of at most ``chunk_words`` words: whole
   paragraphs while they fit, then whole sentences, and a single over-long sentence is split
   by words.
3. Each window after the first starts with the previous window's trailing whole sentences,
   up to ``overlap_words`` words, so an idea cut at a boundary appears in both passages.
4. A passage over ``MAX_PASSAGE_CHARS`` characters (e.g. a pasted long URL) is split again by
   words, so with its title and heading it always fits one embedding input (``MAX_EMBED_CHARS``)
   and is never truncated by the API.

Any change to the output for the same input must bump ``CHUNKER_VERSION``, or
``HEADING_PATH_VERSION`` when only the ``heading_path`` output changes (``search/versions.py``);
golden tests enforce this.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from .models import Section
from .sentences import split_sentences
from .text import MAX_PASSAGE_CHARS, paragraphs, word_count, words

MIN_SECTION_WORDS = 40


@dataclass(frozen=True)
class Chunk:
    """One passage. ``overlap_words`` leading words repeat the end of the previous passage."""

    n: int
    heading: str | None
    text: str
    word_count: int
    overlap_words: int = 0
    # With heading_path on: the headings above the section this passage starts in, then its own.
    # After a merge that can be a later section than the one ``heading`` names.
    path: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Piece:
    """A sentence (or a word-split part of a long one) inside a paragraph."""

    text: str
    words: int
    para: int


def heading_line(path: Sequence[str]) -> str:
    """A heading path as one line: "Running meetings > Agendas"."""
    return " > ".join(path)


@dataclass(frozen=True)
class _Group:
    """Neighbouring sections that become one merged section."""

    members: list[Section]
    trailing: int = 0  # how many members at the end were too short and had nothing after them

    def render(self, heading_path: bool) -> tuple[Section, list[tuple[int, tuple[str, ...]]]]:
        """(the merged section, where each heading path starts as (paragraph index, path)).

        It has the first member's heading; an untitled intro takes the next one. With
        ``heading_path``, every later member whose path differs from the one before it gets a
        line in front of its text: its path, less the leading headings the one before shares.
        """
        own = self.members[: len(self.members) - self.trailing]
        title = next((i for i, s in enumerate(own) if s.heading is not None), None)
        head = self.members[title] if title is not None else Section(None, "")
        blocks: list[str] = []
        starts: list[tuple[int, tuple[str, ...]]] = [(0, head.path)]
        count, shown = 0, head.path
        for i, sec in enumerate(self.members):
            if heading_path and sec.path not in ((), shown) and (title is None or i > title):
                shared = 0
                for a, b in zip(shown, sec.path[:-1], strict=False):
                    if a != b:
                        break
                    shared += 1
                blocks.append(heading_line(sec.path[shared:]))
                starts.append((count, sec.path))
                count, shown = count + 1, sec.path
            blocks.append(sec.text)
            count += len(paragraphs(sec.text))
        return Section(head.heading, "\n\n".join(blocks), head.parents), starts


def _group_small_sections(sections: Sequence[Section], min_words: int) -> list[_Group]:
    """Sections under ``min_words`` grouped with the following one (the previous one if last).
    Only the sections' own words count, so ``heading_path`` never changes what merges."""
    out: list[_Group] = []
    pending: list[Section] = []
    for sec in sections:
        if not sec.text.strip():
            continue
        pending.append(sec)
        if sum(word_count(s.text) for s in pending) >= min_words:
            out.append(_Group(pending))
            pending = []
    if pending and out:
        out[-1] = _Group([*out[-1].members, *pending], trailing=len(pending))
    elif pending:
        out.append(_Group(pending))
    return out


def merge_small_sections(
    sections: Sequence[Section], min_words: int = MIN_SECTION_WORDS, *, heading_path: bool = False
) -> list[Section]:
    """Merge sections under ``min_words`` into the following one (the previous one if last)."""
    return [g.render(heading_path)[0] for g in _group_small_sections(sections, min_words)]


def heading_path_matters(sections: Sequence[Section]) -> bool:
    """Whether ``heading_path`` changes this post's passages: a section sits under another
    heading, or a merge would hide one."""
    if any(s.parents for s in sections):
        return True
    plain, full = (merge_small_sections(sections, heading_path=on) for on in (False, True))
    return [s.text for s in plain] != [s.text for s in full]


def _pieces(section_text: str, limit: int) -> list[list[_Piece]]:
    """Paragraphs of a section as lists of pieces, each piece at most ``limit`` words."""
    out: list[list[_Piece]] = []
    for p_index, para in enumerate(paragraphs(section_text)):
        para_pieces: list[_Piece] = []
        for sentence in split_sentences(para):
            ws = words(sentence)
            for i in range(0, len(ws), limit):
                part = ws[i : i + limit]
                para_pieces.append(_Piece(" ".join(part), len(part), p_index))
        out.append(para_pieces)
    return out


def _render(pieces: list[_Piece]) -> str:
    """Join pieces: a space inside a paragraph, a blank line between paragraphs."""
    text = ""
    for i, piece in enumerate(pieces):
        if i:
            text += "\n\n" if piece.para != pieces[i - 1].para else " "
        text += piece.text
    return text


def _overlap_tail(window: list[_Piece], overlap_words: int) -> list[_Piece]:
    """Trailing whole pieces of a window totalling at most ``overlap_words`` words."""
    tail: list[_Piece] = []
    total = 0
    for piece in reversed(window):
        if total + piece.words > overlap_words:
            break
        tail.insert(0, piece)
        total += piece.words
    return tail


def _pack(section_text: str, limit: int, overlap_words: int) -> list[tuple[list[_Piece], int]]:
    """Greedy windows for one section, as (pieces, number of leading overlap pieces)."""
    windows: list[tuple[list[_Piece], int]] = []
    cur: list[_Piece] = []
    cur_words = 0
    overlap_count = 0

    def close() -> None:
        nonlocal cur, cur_words, overlap_count
        windows.append((cur, overlap_count))
        tail = _overlap_tail(cur, overlap_words)
        cur, cur_words, overlap_count = list(tail), sum(p.words for p in tail), len(tail)

    for para_pieces in _pieces(section_text, limit):
        para_words = sum(p.words for p in para_pieces)
        if cur_words + para_words <= limit:
            cur.extend(para_pieces)
            cur_words += para_words
            continue
        for piece in para_pieces:
            if cur_words + piece.words > limit and len(cur) > overlap_count:
                close()
            if cur_words + piece.words > limit:
                # the overlap plus this piece won't fit: start the window without overlap
                cur, cur_words, overlap_count = [], 0, 0
            cur.append(piece)
            cur_words += piece.words
    if len(cur) > overlap_count:
        windows.append((cur, overlap_count))
    return windows


def _solid(text: str) -> int:
    """Characters that aren't whitespace: a position that survives re-joining the text."""
    return sum(len(w) for w in text.split())


def _paragraph_at(pieces: list[_Piece], offset: int) -> int:
    """The paragraph holding the non-whitespace character at ``offset``."""
    for piece in pieces:
        offset -= _solid(piece.text)
        if offset < 0:
            return piece.para
    return pieces[-1].para


_TOKEN_RE = re.compile(r"\S+|\s+")


def _token_guard(text: str, limit: int = MAX_PASSAGE_CHARS) -> list[str]:
    """Split text that is over the token estimate (e.g. a pasted long URL): words are packed
    greedily up to the character limit, only a word that is itself over the limit is cut, and
    whitespace (including paragraph breaks) inside each part is kept."""
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    cur = ""
    for token in _TOKEN_RE.findall(text):
        pieces = [token] if len(token) <= limit or token.isspace() else [
            token[i : i + limit] for i in range(0, len(token), limit)
        ]  # fmt: skip
        for piece in pieces:
            if len(cur) + len(piece) > limit and cur.strip():
                parts.append(cur.strip())
                cur = ""
            cur += piece
    if cur.strip():
        parts.append(cur.strip())
    return parts


def chunk_sections(
    sections: Sequence[Section],
    chunk_words: int = 300,
    overlap_words: int = 50,
    *,
    heading_path: bool = False,
) -> list[Chunk]:
    """Passages for one cleaned post, numbered from 0 in reading order."""
    if chunk_words <= 0 or not 0 <= overlap_words < chunk_words:
        raise ValueError("need chunk_words > 0 and 0 <= overlap_words < chunk_words")
    chunks: list[Chunk] = []
    for group in _group_small_sections(sections, MIN_SECTION_WORDS):
        sec, starts = group.render(heading_path)
        for pieces, overlap_count in _pack(sec.text, chunk_words, overlap_words):
            text = _render(pieces)
            overlap = sum(p.words for p in pieces[:overlap_count])
            parts = _token_guard(text)
            if len(parts) > 1 and overlap_count:
                # Splitting an oversized window: drop its overlap so no part is only a repeat.
                pieces, overlap_count = pieces[overlap_count:], 0
                parts = _token_guard(_render(pieces))
                overlap = 0
            done = sum(_solid(p.text) for p in pieces[:overlap_count])  # where the new text starts
            for i, part in enumerate(parts):
                # the section this passage's new text starts in, not the first one merged into it
                para = _paragraph_at(pieces, done)
                path = next(p for start, p in reversed(starts) if start <= para)
                done = sum(_solid(p) for p in parts[: i + 1])
                chunks.append(
                    Chunk(
                        n=len(chunks),
                        heading=sec.heading,
                        text=part,
                        word_count=word_count(part),
                        overlap_words=overlap if i == 0 else 0,
                        path=path if heading_path else (),
                    )
                )
    return chunks
