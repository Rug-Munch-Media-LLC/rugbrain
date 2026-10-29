"""MinHash-LSH recall for news near-duplicates (no embedding call per item).

Why this exists: exact-content dedupe finds ZERO groups in the live feed
(every row carries unique HTML noise), and ``near_dup.NearDuplicateIndex``
only compares against a 2048-entry / 1-hour sliding window at cosine 0.92 —
a threshold tuned for same-hour rewrites. Neither can collapse the same story
republished across days, which is where the feed's N-copies problem lives.

This module supplies the missing RECALL stage:

* **normalise** — title + lede only (never the body), NFKC-folded, source
  suffix, redaction tokens and punctuation removed. Titles are the one field
  every publisher keeps stable across a republish.
* **shingle** — word 3-shingles of the normalised text.
* **MinHash** — 64 permutations via affine universal hashing over ONE
  blake2b digest per shingle, so the cost is one hash per shingle instead of
  64. Pure stdlib, no model, no network.
* **LSH** — 16 bands x 4 rows; two items are candidates when any band agrees.
  Recall is ~0.98 at Jaccard 0.6 for this split, which is well below the
  cosine confirm threshold, so the confirm stage stays authoritative.

Precision is deliberately NOT decided here. :func:`confirm_cosine` is the
existing cosine similarity (same vectors Qdrant already stores, so it costs
no embed call) applied at 0.85-0.88 — not 0.92, which only ever matched
same-hour rewrites.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import defaultdict

__all__ = [
    "BANDS",
    "CONFIRM_COSINE",
    "ROWS",
    "SHINGLE_K",
    "confirm_cosine",
    "cosine",
    "lsh_bands",
    "minhash_signature",
    "normalize_for_dedupe",
    "shingles",
]

#: 64 hashes as 32 bands x 2 rows. Deliberately high RECALL: P(candidate) is
#: 0.98 at Jaccard 0.33, because a two-word rewrite of a six-word headline is
#: exactly the duplicate that matters and 16x4 missed it (measured: a Coinbase
#: headline rewritten from "launches" to "starts" produced no candidate).
#: The confirm stage is what enforces precision, so recall is the cheap side.
BANDS = 32
ROWS = 2
HASHES = BANDS * ROWS

#: Word 3-shingles: short enough to survive rewording, long enough to keep
#: distinct stories apart ("bitcoin etf inflow" vs "bitcoin etf outflow").
SHINGLE_K = 3

#: Confirm threshold. 0.92 was tuned for same-hour rewrites and misses the
#: cross-day cluster; 0.86 sits in the requested 0.85-0.88 band.
CONFIRM_COSINE = 0.86

_MERSENNE = (1 << 61) - 1

#: Words that carry no event identity — they appear in every headline.
_STOP = frozenset(
    ["the", "a", "an", "and", "or", "for", "to", "of", "in", "on", "at", "as", "is", "are", "was", "were", "be", "by", "with", "from", "its", "it", "this", "that", "after", "before", "over", "under", "new", "says", "say", "said", "will", "would", "could", "has", "have", "had", "not", "but", "more", "than", "into", "up", "down", "out"]
)

#: Trailing " - Decrypt" / " | CoinDesk" publisher suffix.
_SOURCE_SUFFIX = re.compile(r"\s+[-|–—]\s+[A-Za-z0-9 .&']{2,30}$")  # noqa: RUF001
#: Privacy-layer artefacts that differ per mirror but mean the same story.
_REDACTION = re.compile(r"\[(?:ORGANIZATION|PERSON|LOCATION|EMAIL|PHONE)[ _-]?REDACTED\]")
_NON_WORD = re.compile(r"[^a-z0-9 ]+")
_DIGITS = re.compile(r"\b\d[\d.,]*\b")


def normalize_for_dedupe(title: str, lede: str = "") -> str:
    """Canonical token string for identity: title + first lede sentence.

    Numbers are preserved (``4,603`` vs ``950`` is a different story); source
    suffixes, redactions, punctuation and stopwords are not.
    """
    text = unicodedata.normalize("NFKC", f"{title or ''} {lede or ''}").lower()
    text = _REDACTION.sub(" ", text)
    text = _SOURCE_SUFFIX.sub("", text)
    text = _NON_WORD.sub(" ", text)
    tokens = [tok for tok in text.split() if tok not in _STOP]
    return " ".join(tokens[:60])


def shingles(text: str, k: int = SHINGLE_K) -> set[str]:
    """Word k-shingles; bigrams for short texts so a 6-word headline still has
    enough overlap surface for a one-word rewrite to collide."""
    tokens = text.split()
    if not tokens:
        return set()
    width = 2 if len(tokens) < 10 else k
    if len(tokens) < width:
        return {" ".join(tokens)}
    return {" ".join(tokens[i : i + width]) for i in range(len(tokens) - width + 1)}


def _h64(token: str) -> int:
    return int.from_bytes(hashlib.blake2b(token.encode(), digest_size=8).digest(), "big")


#: Deterministic affine permutations (a, b) for the 64 minhash functions.
_PERMS: tuple[tuple[int, int], ...] = tuple(
    (
        (_h64(f"a{i}") | 1) % _MERSENNE,
        _h64(f"b{i}") % _MERSENNE,
    )
    for i in range(HASHES)
)


def minhash_signature(shingles_set: set[str]) -> tuple[int, ...]:
    """64-value MinHash signature; one blake2b per shingle, then cheap math."""
    if not shingles_set:
        return tuple([0] * HASHES)
    base = [_h64(sh) for sh in shingles_set]
    return tuple(min(((a * h + b) % _MERSENNE) for h in base) for a, b in _PERMS)


def lsh_bands(signature: tuple[int, ...]) -> list[tuple[int, int]]:
    """(band index, band hash) keys for bucket lookup."""
    keys: list[tuple[int, int]] = []
    for band in range(BANDS):
        chunk = signature[band * ROWS : (band + 1) * ROWS]
        keys.append((band, _h64(",".join(map(str, chunk)))))
    return keys


def cosine(a: list[float], b: list[float]) -> float:
    """Plain cosine over two stored vectors (no embedder call)."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(x * x for x in b) ** 0.5
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def confirm_cosine(sim: float, threshold: float = CONFIRM_COSINE) -> bool:
    """Confirm stage: a MinHash candidate becomes a duplicate only here."""
    return sim >= threshold


class MinHashLSH:
    """Band-bucketed LSH index over (item_id -> normalised text)."""

    def __init__(self) -> None:
        self._buckets: dict[tuple[int, int], list[str]] = defaultdict(list)
        self._signatures: dict[str, tuple[int, ...]] = {}

    def add(self, item_id: str, text: str) -> list[str]:
        """Index *text*; return the candidate ids already in its buckets."""
        sig = minhash_signature(shingles(text))
        self._signatures[item_id] = sig
        candidates: list[str] = []
        for key in lsh_bands(sig):
            for other in self._buckets[key]:
                if other != item_id and other not in candidates:
                    candidates.append(other)
            self._buckets[key].append(item_id)
        return candidates

    def signature(self, item_id: str) -> tuple[int, ...]:
        return self._signatures.get(item_id, ())


def jaccard_estimate(a: tuple[int, ...], b: tuple[int, ...]) -> float:
    """MinHash Jaccard estimate — the candidate score before cosine confirm."""
    if not a or not b:
        return 0.0
    return sum(1 for x, y in zip(a, b, strict=False) if x == y) / len(a)
