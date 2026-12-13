"""From post records to the passages that get indexed (pure; no I/O).

The indexer and the data quality report both use these steps, so what the report counts is
what the index holds: boilerplate found per newsletter, then each cleaned post split into
passages.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ..config import SearchConfig
from .boilerplate import Boilerplate, find_boilerplate
from .chunking import Chunk, chunk_sections
from .models import Post, Section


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


def split_passages(clean_sections: Sequence[Section], search: SearchConfig) -> list[Chunk]:
    """A cleaned post's passages, with the configured sizes."""
    return chunk_sections(list(clean_sections), search.chunk_words, search.chunk_overlap_words)
