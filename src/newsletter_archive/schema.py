"""JSON Schema for {source}/posts/{slug}.json (schema_version 2)."""

from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator

from .errors import ExtractError
from .models import POST_ID_PATTERN, SLUG_PATTERN

# 2: adds `source`, and `id` became "<source>/<slug>". Version-1 files belong to the old
# single-newsletter layout; only `archive migrate` reads them.
SCHEMA_VERSION = 2

POST_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Archived newsletter post",
    "type": "object",
    "additionalProperties": False,
    "required": [
        "schema_version",
        "id",
        "source",
        "url",
        "title",
        "subtitle",
        "author",
        "published_date",
        "categories",
        "word_count",
        "summary",
        "sections",
        "text",
        "links",
        "content_hash",
        "fetched_at",
        "status",
    ],
    "properties": {
        "schema_version": {"const": SCHEMA_VERSION},
        "id": {"type": "string", "pattern": POST_ID_PATTERN},
        "source": {"type": "string", "pattern": SLUG_PATTERN},
        "url": {"type": "string", "pattern": "^https?://"},
        "title": {"type": "string", "minLength": 1},
        "subtitle": {"type": ["string", "null"]},
        "author": {"type": "string", "minLength": 1},
        "published_date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
        "categories": {"type": "array", "items": {"type": "string"}},
        "word_count": {"type": "integer", "minimum": 0},
        "summary": {"type": "string"},
        "sections": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["heading", "level", "text"],
                "properties": {
                    "heading": {"type": ["string", "null"]},
                    "level": {"type": "integer", "minimum": 0, "maximum": 6},
                    "text": {"type": "string", "minLength": 1},
                    # optional: files written before it existed stay valid (read as no parents)
                    "parents": {"type": "array", "items": {"type": "string", "minLength": 1}},
                },
            },
        },
        "text": {"type": "string"},
        "links": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["text", "url"],
                "properties": {
                    "text": {"type": "string"},
                    "url": {"type": "string", "pattern": "^https?://"},
                },
            },
        },
        "content_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        "fetched_at": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"},
        "status": {"enum": ["ok", "partial"]},
    },
}

_validator = Draft202012Validator(POST_SCHEMA)


def validate_post(record: dict[str, Any]) -> None:
    """Raises ExtractError naming the first field that breaks the post schema."""
    errors = sorted(_validator.iter_errors(record), key=lambda e: list(e.path))
    if errors:
        e = errors[0]
        where = "/".join(str(p) for p in e.path) or "(root)"
        raise ExtractError(f"schema: {where}: {e.message}")
    if not record["id"].startswith(record["source"] + "/"):
        raise ExtractError(f"schema: id: {record['id']!r} is not in source {record['source']!r}")
