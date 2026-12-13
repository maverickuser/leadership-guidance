"""From post records to the passages that get indexed (pure; no I/O).

The indexer and the data quality report both use these steps, so what the report counts is
what the index holds: boilerplate found per newsletter, then each cleaned post split into
passages.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from ..config import SearchConfig
from .boilerplate import Boilerplate, find_boilerplate
from .chunking import Chunk, chunk_sections, heading_line
from .models import Post, Section
from .text import EMBED_PREFIX_CHARS, normalize_for_matching

PREFIX_LABEL_CHARS = 20  # "title: … | text: …\\n" around the title and heading


LONG_BODY_CHARS = 4000  # about twice a full 300-word passage: only lists of links get here


def boilerplate_by_source(posts: Mapping[str, Post], search: SearchConfig) -> dict[str, Boilerplate]:
    """Each newsletter's own boilerplate: a paragraph that repeats across one newsletter's
    posts is never stripped from another newsletter's posts."""
    by_source: dict[str, dict[str, list[Section]]] = {}
    for pid, post in posts.items():
        by_source.setdefault(post.source, {})[pid] = list(post.sections)
    return {
        source: find_boilerplate(
            group, min_posts=search.boilerplate_min_posts, similarity=search.boilerplate_similarity
        )
        for source, group in sorted(by_source.items())
    }


def matching_sections(sections: Iterable[Section], skip_headings: Sequence[str]) -> tuple[int, ...]:
    """Positions of the sections under a listed heading: their own or any above them. Whole
    headings are compared, ignoring case, accents and punctuation."""
    listed = {normalize_for_matching(h) for h in skip_headings}
    return tuple(
        i
        for i, sec in enumerate(sections)
        if any(normalize_for_matching(h) in listed for h in (*sec.parents, sec.heading or ""))
    )


def sections_to_skip(
    sections: Sequence[Section], skip_headings: Sequence[str]
) -> tuple[tuple[int, ...], bool]:
    """(positions to leave out, whether every section matched). When every section matches,
    nothing is left out: a post is never emptied by the skip list."""
    matched = matching_sections(sections, skip_headings)
    everything = bool(matched) and len(matched) == len(sections)
    return ((), True) if everything else (matched, False)


def split_passages(clean_sections: Sequence[Section], search: SearchConfig) -> list[Chunk]:
    """A cleaned post's passages, with the configured sizes."""
    return chunk_sections(
        clean_sections, search.chunk_words, search.chunk_overlap_words, heading_path=search.heading_path
    )


def fit_path(title: str, path: Sequence[str], body: str) -> str:
    """The heading path as it is embedded. If it doesn't fit beside the title it loses its
    outermost headings first, and is cut only when the last one is still too long, so the
    passage text always fits. A very long passage keeps just its own heading, as without paths:
    it may be close to the local model's token limit, where a longer path would make it fail."""
    if len(body) > LONG_BODY_CHARS:
        path = path[-1:]
    room = max(0, EMBED_PREFIX_CHARS - PREFIX_LABEL_CHARS - len(title))
    while len(path) > 1 and len(heading_line(path)) > room:
        path = path[1:]
    return heading_line(path)[:room]
