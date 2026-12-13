"""Post fingerprint: a hash of everything that shapes a post's index entries (pure).

When the fingerprint changes, the post is re-indexed; when it doesn't, nothing is done. It
covers the stored post fields, the cleaned text (so a newly detected boilerplate paragraph
changes it), chunk settings and the versions of every step that writes to the index.
``fetched_at`` is left out: re-fetching an unchanged page shouldn't re-index it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Any

from ..config import SearchConfig
from .chunking import heading_path_matters
from .embeddings import input_format
from .models import Post, Section
from .versions import CHUNKER_VERSION, HEADING_PATH_VERSION, SUMMARY_PROMPT_VERSION


def fingerprint_payload(
    post: Post,
    clean_sections: Sequence[Section],
    search: SearchConfig,
    model: str | None = None,
    skipped: Sequence[int] = (),
) -> dict[str, Any]:
    """``model`` is the embedding model of the index version being written (default: the
    configured one). Only its input format version is included, so a Gemini version's
    fingerprints stay the same whatever model the config names.

    ``skipped``, ``heading_path`` and ``index_subtitle`` are added only when they change this post's rows, so
    switching one on re-indexes just the posts it affects, and leaving both off re-indexes none.
    """
    summaries = search.summaries
    extra: dict[str, Any] = {}
    if skipped:
        extra["skipped"] = list(skipped)
    if search.heading_path:
        indexed = [s for i, s in enumerate(clean_sections) if i not in set(skipped)]
        if heading_path_matters(indexed):
            extra["heading_path"] = [HEADING_PATH_VERSION, [list(s.path) for s in indexed]]
    if search.index_subtitle and summaries.enabled and post.subtitle:
        extra["index_subtitle"] = True
    return extra | {
        "post_id": post.id,
        "source": post.source,
        "title": post.title,
        "subtitle": post.subtitle,
        "author": post.author,
        "url": post.url,
        "published_date": post.published_date,
        "categories": sorted(post.categories),
        "status": post.status,
        "word_count": post.word_count,
        "sections": [[s.heading, s.text] for s in clean_sections],
        "chunker_version": CHUNKER_VERSION,
        "chunk_words": search.chunk_words,
        "chunk_overlap_words": search.chunk_overlap_words,
        "embed_input_version": input_format(model or search.embedding_model).version,
        "summaries": (
            {
                "model": summaries.model,
                "thinking_level": summaries.thinking_level,
                "prompt_version": SUMMARY_PROMPT_VERSION,
            }
            if summaries.enabled
            else None
        ),
    }


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def post_fingerprint(
    post: Post,
    clean_sections: Sequence[Section],
    search: SearchConfig,
    model: str | None = None,
    skipped: Sequence[int] = (),
) -> str:
    payload = canonical_json(fingerprint_payload(post, clean_sections, search, model, skipped))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
