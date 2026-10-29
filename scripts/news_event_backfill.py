#!/usr/bin/env python3
"""Backfill ``event_id`` onto already-ingested news points (payload only).

Rows ingested before the event identity existed carry no ``event_id``, so
retrieval would group them one-per-row. This script recomputes the id from
each point's stored title/lede and writes it with Qdrant's ``set_payload``.

It is NOT a re-ingest:

* no embedding call, no vector change, no delete, no re-upsert;
* the only mutation is adding one payload key per point;
* ``--dry-run`` is the DEFAULT — it reports how many points would change and
  exits; ``--apply`` is the explicit opt-in.

Run it against the live collection only after the code is deployed, so the
ingest path and the backfill mint the same id from the same function
(``rugbrain.news_event_id.event_id_for``).

    python3 scripts/news_event_backfill.py                        # report only
    python3 scripts/news_event_backfill.py --apply --limit 5000    # bounded write
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from rugbrain.news_event_id import event_id_for
from rugbrain.news_qdrant_read import post

_PAYLOAD_KEYS = ["metadata.event_id", "metadata.title", "metadata.summary", "content"]


def _event_of(point: dict[str, Any]) -> str:
    """The id this point SHOULD carry; ``""`` when it already has one."""
    payload = point.get("payload") or {}
    meta = payload.get("metadata") or {}
    if meta.get("event_id"):
        return ""
    title = str(meta.get("title") or "") or str(payload.get("content") or "")[:120]
    return event_id_for(title, str(meta.get("summary") or meta.get("description") or ""))


def _plan_page(points: list[dict[str, Any]], limit: int) -> dict[str, list[str]]:
    """event_id -> point ids for the rows on this page that lack one."""
    batch: dict[str, list[str]] = {}
    seen = 0
    for point in points:
        if seen >= limit:
            break
        event = _event_of(point)
        if event:
            batch.setdefault(event, []).append(str(point["id"]))
            seen += 1
    return batch


def _write_page(collection: str, batch: dict[str, list[str]]) -> int:
    """set_payload for one page — payload only, never a vector write."""
    written = 0
    for event, ids in batch.items():
        post(
            f"/collections/{collection}/points/payload?wait=true",
            {"payload": {"event_id": event}, "points": ids},
        )
        written += len(ids)
    return written


def backfill(collection: str, apply: bool, limit: int) -> dict[str, Any]:
    """Report (and optionally write) missing ``event_id`` values."""
    stats: dict[str, Any] = {
        "collection": collection, "scanned": 0, "missing": 0, "written": 0,
        "distinct_events": 0, "applied": apply, "limit": limit,
    }
    distinct: set[str] = set()
    offset: Any = None
    while stats["missing"] < limit:
        body: dict[str, Any] = {"limit": 500, "with_payload": _PAYLOAD_KEYS, "with_vector": False}
        if offset is not None:
            body["offset"] = offset
        result = post(f"/collections/{collection}/points/scroll", body)["result"]
        points = result["points"]
        stats["scanned"] += len(points)
        batch = _plan_page(points, limit - stats["missing"])
        stats["missing"] += sum(len(ids) for ids in batch.values())
        if apply:
            stats["written"] += _write_page(collection, batch)
        distinct |= set(batch)
        offset = result.get("next_page_offset")
        if not points or offset is None:
            break
    stats["distinct_events"] = len(distinct)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="backfill event_id (payload only)")
    parser.add_argument("--collection", default=os.getenv("RAG_QDRANT_COLLECTION", "news_v2_8b"))
    parser.add_argument("--apply", action="store_true", help="write (default: dry run)")
    parser.add_argument("--limit", type=int, default=100_000)
    args = parser.parse_args()
    print(json.dumps(backfill(args.collection, args.apply, args.limit), indent=2))


if __name__ == "__main__":
    sys.exit(main())
