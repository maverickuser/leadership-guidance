"""Find paragraphs repeated across many posts (welcome intros, sign-offs) and remove them
before chunking (pure; no I/O).

A paragraph of at least ``min_words`` words is boilerplate when it, or a near-duplicate of it,
appears in at least ``min_posts`` distinct posts. Near-duplicates are found with MinHash over
word 5-gram shingles, LSH banding for candidate pairs, an exact Jaccard check, and union-find
to group them. The set is data-driven (no site text in the code) and recomputed every run.
"""

from __future__ import annotations

import hashlib
import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

import numpy as np

from .models import Section
from .text import normalize_for_matching, paragraphs, word_count

SHINGLE_WORDS = 5
NUM_PERM = 64
BANDS = 16  # 16 bands x 4 rows: pairs above ~0.5 similarity become candidates
ROWS = NUM_PERM // BANDS
_PRIME = (1 << 61) - 1
_rng = np.random.default_rng(20261101)  # fixed: same input, same clusters
_A = _rng.integers(1, 1 << 29, size=NUM_PERM, dtype=np.uint64)
_B = _rng.integers(0, 1 << 29, size=NUM_PERM, dtype=np.uint64)
SAMPLE_CHARS = 200
LOSS_WARN_FRACTION = 0.2

log = logging.getLogger("newsletter_archive.search.boilerplate")


def _key(norm: str) -> str:
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def paragraph_key(paragraph: str) -> str:
    """Identity of a paragraph for boilerplate matching: hash of its normalised text."""
    return _key(normalize_for_matching(paragraph))


def _shingles(norm: str) -> frozenset[str]:
    ws = norm.split()
    if len(ws) <= SHINGLE_WORDS:
        return frozenset([norm])
    return frozenset(" ".join(ws[i : i + SHINGLE_WORDS]) for i in range(len(ws) - SHINGLE_WORDS + 1))


def _signature(shingles: Iterable[str]) -> np.ndarray:
    # 32-bit shingle hashes keep a*x + b below 2**61, so uint64 arithmetic never overflows.
    x = np.array(
        [int.from_bytes(hashlib.blake2b(s.encode("utf-8"), digest_size=4).digest(), "big") for s in shingles],
        dtype=np.uint64,
    )
    signature: np.ndarray = ((np.outer(x, _A) + _B) % _PRIME).min(axis=0)
    return signature


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    return len(a & b) / len(a | b)


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, i: int, j: int) -> None:
        ri, rj = self.find(i), self.find(j)
        if ri != rj:
            self.parent[max(ri, rj)] = min(ri, rj)


@dataclass(frozen=True)
class BoilerplateCluster:
    cluster_id: int
    keys: tuple[str, ...]  # paragraph_key of every distinct wording in the cluster
    post_count: int
    sample: str


@dataclass(frozen=True)
class CleanResult:
    sections: list[Section]
    removed_paragraphs: int
    removed_words: int
    total_words: int

    @property
    def loss_fraction(self) -> float:
        return self.removed_words / self.total_words if self.total_words else 0.0


@dataclass(frozen=True)
class Boilerplate:
    keys: frozenset[str]
    clusters: tuple[BoilerplateCluster, ...]

    def is_boilerplate(self, paragraph: str) -> bool:
        return paragraph_key(paragraph) in self.keys

    def clean(
        self, sections: Sequence[Section], post_id: str | None = None, warn: bool = True
    ) -> CleanResult:
        """Drop boilerplate paragraphs; sections left empty are dropped. Warns when a post
        loses more than ``LOSS_WARN_FRACTION`` of its words (real content may be repeating)."""
        out: list[Section] = []
        removed = removed_words = total = 0
        for sec in sections:
            kept: list[str] = []
            for para in paragraphs(sec.text):
                n = word_count(para)
                total += n
                if self.is_boilerplate(para):
                    removed += 1
                    removed_words += n
                else:
                    kept.append(para)
            if kept:
                out.append(replace(sec, text="\n\n".join(kept)))
        result = CleanResult(out, removed, removed_words, total)
        if warn and result.loss_fraction > LOSS_WARN_FRACTION:
            log.warning(
                "%s: boilerplate filter removed %.0f%% of its words; check the boilerplate list",
                post_id or "a post",
                100 * result.loss_fraction,
            )
        return result


EMPTY = Boilerplate(frozenset(), ())


def merge_boilerplate(parts: Iterable[Boilerplate]) -> Boilerplate:
    """One Boilerplate holding every part's clusters, numbered 1..N. Each paragraph key is kept
    once (the first cluster wins), so the result can be stored with one row per key."""
    clusters: list[BoilerplateCluster] = []
    seen: set[str] = set()
    for part in parts:
        for c in part.clusters:
            keys = tuple(k for k in c.keys if k not in seen)
            if keys:
                seen.update(keys)
                clusters.append(BoilerplateCluster(len(clusters) + 1, keys, c.post_count, c.sample))
    return Boilerplate(frozenset(seen), tuple(clusters))


def find_boilerplate(
    posts: Mapping[str, Sequence[Section]],
    *,
    min_posts: int = 5,
    similarity: float = 0.8,
    min_words: int = 8,
) -> Boilerplate:
    """Boilerplate paragraphs across ``posts`` (post id -> sections)."""
    seen_posts: dict[str, set[str]] = defaultdict(set)
    norms: dict[str, str] = {}
    samples: dict[str, str] = {}
    for post_id in sorted(posts):
        for sec in posts[post_id]:
            for para in paragraphs(sec.text):
                norm = normalize_for_matching(para)
                if len(norm.split()) < min_words:
                    continue
                key = _key(norm)
                seen_posts[key].add(post_id)
                norms.setdefault(key, norm)
                samples.setdefault(key, para)
    keys = sorted(norms)
    if not keys:
        return EMPTY

    shingles = [_shingles(norms[k]) for k in keys]
    signatures = np.stack([_signature(s) for s in shingles])
    uf = _UnionFind(len(keys))
    checked: set[tuple[int, int]] = set()

    def similar(i: int, j: int) -> bool:
        return _jaccard(shingles[i], shingles[j]) >= similarity

    for band in range(BANDS):
        buckets: dict[bytes, list[int]] = defaultdict(list)
        for i, sig in enumerate(signatures):
            buckets[sig[band * ROWS : (band + 1) * ROWS].tobytes()].append(i)
        for members in buckets.values():
            for a_pos, a in enumerate(members):
                for b in members[a_pos + 1 :]:
                    ra, rb = uf.find(a), uf.find(b)
                    if ra == rb or (a, b) in checked:
                        continue
                    checked.add((a, b))
                    # Join only if the pair is similar AND each side is similar to the other
                    # cluster's representative, so chains A~B~C can't drift far from A.
                    if similar(a, b) and similar(a, rb) and similar(b, ra):
                        uf.union(a, b)

    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(len(keys)):
        groups[uf.find(i)].append(i)

    clusters: list[BoilerplateCluster] = []
    for root in sorted(groups):
        members = groups[root]
        post_ids = set().union(*(seen_posts[keys[i]] for i in members))
        if len(post_ids) >= min_posts:
            member_keys = tuple(keys[i] for i in members)
            sample = samples[member_keys[0]][:SAMPLE_CHARS]
            clusters.append(BoilerplateCluster(len(clusters) + 1, member_keys, len(post_ids), sample))
    return Boilerplate(frozenset(k for c in clusters for k in c.keys), tuple(clusters))
