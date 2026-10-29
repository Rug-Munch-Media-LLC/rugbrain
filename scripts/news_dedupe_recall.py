#!/usr/bin/env python3
"""Recall probe: does the pipeline catch duplicates defined WITHOUT it?

Two independent ground truths, neither derived from the LSH index:

* ``identical`` — same normalised title+lede (token set equal),
* ``one_token`` — title token sets differing by exactly one token (a rewrite
  of one word, e.g. "launches" -> "starts", "$351M" -> "$352M").

For each ground-truth pair, report whether LSH produced it as a candidate and
whether the cosine confirm accepted it. Read-only.
"""

from __future__ import annotations

import collections
import json
import sys
from itertools import combinations
from typing import Any

from rugbrain.news_content_gate import assess_content
from rugbrain.news_dedupe import CONFIRM_COSINE, MinHashLSH, cosine, normalize_for_dedupe
from rugbrain.news_qdrant_read import doc_text, scroll, title_lede, vectors

SERVED = ("podcast_episodes", "newsletters", "news_articles_8b")


def _identical_pairs(norm: dict[str, str]) -> list[frozenset[str]]:
    """Ground truth 1: same normalised title+lede."""
    buckets: dict[str, list[str]] = collections.defaultdict(list)
    for pid, text in norm.items():
        if text:
            buckets[text].append(pid)
    return [frozenset(p) for ids in buckets.values() for p in combinations(ids, 2)]


def _one_token_pairs(norm: dict[str, str]) -> list[frozenset[str]]:
    """Ground truth 2: titles differing by exactly one token (a one-word rewrite)."""
    tokens = {pid: set(text.split()) for pid, text in norm.items() if text}
    by_token: dict[str, set[str]] = collections.defaultdict(set)
    for pid, toks in tokens.items():
        for tok in toks:
            by_token[tok].add(pid)
    pairs: set[frozenset[str]] = set()
    for pid, toks in tokens.items():
        for tok in toks:
            for other in by_token[tok]:
                rival = tokens[other]
                if other != pid and len(rival) == len(toks) and len(toks - rival) == 1:
                    pairs.add(frozenset((pid, other)))
    return list(pairs)


def _candidates(kept: list[dict[str, Any]], norm: dict[str, str]) -> set[frozenset[str]]:
    index = MinHashLSH()
    found: set[frozenset[str]] = set()
    for point in kept:
        pid = str(point["id"])
        found |= {frozenset((other, pid)) for other in index.add(pid, norm[pid])}
    return found


def _measured(pairs: list[frozenset[str]], candidates: set[frozenset[str]]) -> dict[str, Any]:
    hit = sum(1 for pair in pairs if pair in candidates)
    return {
        "pairs": len(pairs),
        "lsh_candidates": hit,
        "lsh_recall": round(hit / len(pairs), 3) if pairs else 0.0,
    }


def _confirm_rate(
    pairs: list[frozenset[str]], kept: list[dict[str, Any]], sample: int = 400
) -> dict[str, int]:
    """Cosine confirm over a bounded sample of the rewrite pairs."""
    col_of = {str(p["id"]): p["_col"] for p in kept}
    subset = pairs[:sample]
    by_col: dict[str, list[str]] = collections.defaultdict(list)
    for pair in subset:
        for pid in pair:
            by_col[col_of[pid]].append(pid)
    vecs: dict[str, list[float]] = {}
    for col, ids in by_col.items():
        vecs |= vectors(col, sorted(set(ids)))
    stats = {"checked": 0, "confirmed": 0}
    for pair in subset:
        a, b = tuple(pair)
        if a in vecs and b in vecs:
            stats["checked"] += 1
            if cosine(vecs[a], vecs[b]) >= CONFIRM_COSINE:
                stats["confirmed"] += 1
    return stats


def main() -> None:
    points: list[dict[str, Any]] = []
    for col in SERVED:
        points.extend(scroll(col))
    kept = [p for p in points if assess_content(doc_text(p)).ok]
    norm = {str(p["id"]): normalize_for_dedupe(*title_lede(p)) for p in kept}
    identical = _identical_pairs(norm)
    one_token = _one_token_pairs(norm)
    candidates = _candidates(kept, norm)
    print(
        json.dumps(
            {
                "rows": len(points),
                "kept": len(kept),
                "lsh_candidate_pairs": len(candidates),
                "identical": _measured(identical, candidates),
                "one_token": _measured(one_token, candidates),
                "one_token_confirm": _confirm_rate(one_token, kept),
                "confirm_threshold": CONFIRM_COSINE,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    sys.exit(main())
