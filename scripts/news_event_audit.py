#!/usr/bin/env python3
"""Offline audit: content gate + MinHash-LSH dedupe + event identity.

Read-only. Scrolls the served news collections, applies the ingest gate, runs
the LSH recall stage, confirms candidates with the cosine of the vectors
Qdrant already holds (no embed call), clusters into events and prints the
composition of what a feed query would return.

    python3 scripts/news_event_audit.py                  # live, read-only
    python3 scripts/news_event_audit.py --json out.json  # + machine output
    python3 scripts/news_event_audit.py --pairs 30       # labelled-sample dump

Nothing is written to Qdrant. The backfill that adds ``event_id`` to existing
points is a separate, explicitly-invoked script (``news_event_backfill.py``).
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
from typing import Any

from rugbrain.news_content_gate import assess_content
from rugbrain.news_dedupe import CONFIRM_COSINE, MinHashLSH, cosine, normalize_for_dedupe
from rugbrain.news_event_id import event_id_for
from rugbrain.news_qdrant_read import doc_text, scroll, title_lede, vectors

SERVED = ("podcast_episodes", "newsletters", "news_articles_8b")
_HIDDEN = ("by_id", "events_map", "sims", "candidates", "confirmed")


class Union:
    """Union-find over confirmed duplicate pairs."""

    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.parent.setdefault(x, x)
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _gate(points: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], collections.Counter[str]]:
    """Split rows into kept/rejected, counting the rejection reason."""
    rejected: collections.Counter[str] = collections.Counter()
    kept: list[dict[str, Any]] = []
    for point in points:
        verdict = assess_content(doc_text(point))
        if verdict.ok:
            kept.append(point)
        else:
            rejected[verdict.reason.split(":")[0]] += 1
    return kept, rejected


def _candidates(kept: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """LSH candidate pairs over normalised title+lede."""
    index = MinHashLSH()
    pairs: list[tuple[str, str]] = []
    for point in kept:
        pid = str(point["id"])
        title, lede = title_lede(point)
        pairs.extend((other, pid) for other in index.add(pid, normalize_for_dedupe(title, lede)))
    return pairs


def _confirm(
    kept: list[dict[str, Any]], pairs: list[tuple[str, str]]
) -> dict[tuple[str, str], float]:
    """Cosine of the stored vectors, only for the candidate pairs."""
    by_id = {str(p["id"]): p for p in kept}
    sims: dict[tuple[str, str], float] = {}
    for col in {p["_col"] for p in kept}:
        ids = sorted({i for pair in pairs for i in pair if by_id[i]["_col"] == col})
        vecs = vectors(col, ids)
        for a, b in pairs:
            if (a, b) not in sims and a in vecs and b in vecs:
                sims[(a, b)] = round(cosine(vecs[a], vecs[b]), 4)
    return sims


def build(points: list[dict[str, Any]]) -> dict[str, Any]:
    """Gate every row, cluster the survivors, return the audit report."""
    kept, rejected = _gate(points)
    pairs = _candidates(kept)
    sims = _confirm(kept, pairs)
    confirmed = [(a, b, s) for (a, b), s in sims.items() if s >= CONFIRM_COSINE]

    by_id = {str(p["id"]): p for p in kept}
    union = Union()
    for a, b, _ in confirmed:
        union.union(a, b)

    events: dict[str, list[str]] = collections.defaultdict(list)
    for pid in by_id:
        title, lede = title_lede(by_id[union.find(pid)])
        events[event_id_for(title, lede)].append(pid)
    multi = {k: v for k, v in events.items() if len(v) > 1}

    return {
        "rows": len(points),
        "kept": len(kept),
        "rejected": sum(rejected.values()),
        "rejected_by_reason": dict(rejected),
        "lsh_candidate_pairs": len(pairs),
        "confirmed_pairs": len(confirmed),
        "events": len(events),
        "multi_copy_events": len(multi),
        "copies_collapsed": sum(len(v) - 1 for v in multi.values()),
        "rows_after_collapse": len(events),
        "composition": dict(collections.Counter(p["_col"] for p in kept)),
        "confirmed": confirmed,
        "by_id": by_id,
        "events_map": events,
        "sims": sims,
        "candidates": pairs,
    }


def dump_pairs(report: dict[str, Any], n: int) -> list[dict[str, Any]]:
    """Labelled-sample export: confirmed pairs first, then borderline ones."""
    by_id = report["by_id"]
    conf = sorted(report["confirmed"], key=lambda t: -t[2])[:n]
    rest = sorted(
        ((a, b, s) for (a, b), s in report["sims"].items() if s < CONFIRM_COSINE),
        key=lambda t: -t[2],
    )[: max(0, n - len(conf))]
    out = []
    for rank, (a, b, sim) in enumerate(list(conf) + list(rest)):
        ta, la = title_lede(by_id[a])
        tb, lb = title_lede(by_id[b])
        out.append(
            {
                "n": rank + 1,
                "sim": sim,
                "confirmed": sim >= CONFIRM_COSINE,
                "a": {"col": by_id[a]["_col"], "title": ta[:160], "lede": la[:200]},
                "b": {"col": by_id[b]["_col"], "title": tb[:160], "lede": lb[:200]},
            }
        )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="news gate + dedupe + event audit")
    parser.add_argument("--json", default="", help="write the full report here")
    parser.add_argument("--pairs", type=int, default=0, help="dump N labelable pairs")
    parser.add_argument("--collections", default=",".join(SERVED))
    args = parser.parse_args()

    points: list[dict[str, Any]] = []
    for col in args.collections.split(","):
        points.extend(scroll(col.strip()))
    report = build(points)

    if args.pairs:
        print(json.dumps(dump_pairs(report, args.pairs), indent=2))
        return

    slim = {k: v for k, v in report.items() if k not in _HIDDEN}
    print(json.dumps(slim, indent=2))
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(
                {
                    "summary": slim,
                    "confirmed": report["confirmed"],
                    "events": {k: v for k, v in report["events_map"].items() if len(v) > 1},
                },
                fh,
                indent=2,
            )


if __name__ == "__main__":
    sys.exit(main())
