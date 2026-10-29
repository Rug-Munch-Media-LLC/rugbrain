"""Purge Qdrant news points whose Postgres row is gone (orphan cleanup).

Split out of ``scripts/news_to_rag.py``: the script was 690 lines and
shrink-only, and this was the one self-contained block inside it. Same
behaviour, same lockfile protocol, one caller.

Two orphan classes are removed:
  1. Legacy "story aggregation" points that carry no ``metadata.news_id`` at
     all (pre-pipeline schema).
  2. Points whose ``metadata.news_id`` no longer exists in Postgres
     ``news_items`` (rows pruned/never committed).

Deleting by explicit id list only — never ``delete by filter`` before a
write, and never ``delete_collection`` on a live name.
"""

from __future__ import annotations

import asyncio
import fcntl
import logging
from typing import Any

import httpx

log = logging.getLogger("news_purge")

__all__ = ["purge_orphans"]


async def purge_orphans(
    resolve_connect: Any,
    collection: str,
    lock_path: str,
) -> dict[str, Any]:
    """Delete Qdrant ``news`` (alias of ``news_v2``) points with no news_items row.

    Two orphan classes are removed:
      1. Legacy "story aggregation" points that carry no ``metadata.news_id``
         at all (pre-pipeline schema).
      2. Points whose ``metadata.news_id`` no longer exists in Postgres
         ``news_items`` (rows pruned/never committed).

    Runs under the same lockfile as the ingest pipeline so a purge never
    races an embed run. Deleting via the ``news`` alias hits the same
    underlying ``news_v2`` collection the pipeline writes to.
    """
    lock = await asyncio.to_thread(open, lock_path, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log.warning("lock_held_skipping (another news_to_rag run in progress)")
        return {"status": "skipped", "reason": "lock_held"}

    conn, qdrant_base, __base = await resolve_connect()
    stats: dict[str, Any] = {
        "points_scanned": 0,
        "legacy_no_news_id": 0,
        "missing_from_db": 0,
        "points_deleted": 0,
        "errors": 0,
    }

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            # 1. Scroll every point id + its metadata.news_id (payload only,
            #    no vectors — cheap).
            news_id_by_point: dict[str, str | None] = {}
            next_offset: object = None
            while True:
                scroll_payload: dict[str, Any] = {
                    "limit": 1000,
                    "with_payload": ["metadata"],
                    "with_vector": False,
                }
                if next_offset is not None:
                    scroll_payload["offset"] = next_offset
                r = await client.post(
                    f"{qdrant_base}/collections/{collection}/points/scroll",
                    json=scroll_payload,
                )
                if r.status_code != 200:
                    stats["errors"] += 1
                    log.warning(
                        "qdrant_scroll_failed status=%d body=%s", r.status_code, r.text[:300]
                    )
                    break
                result = r.json().get("result", {})
                points = result.get("points", [])
                stats["points_scanned"] += len(points)
                for p in points:
                    metadata = (p.get("payload") or {}).get("metadata") or {}
                    news_id = metadata.get("news_id")
                    news_id_by_point[str(p["id"])] = news_id if isinstance(news_id, str) else None
                next_offset = result.get("next_page_offset")
                if not points or next_offset is None:
                    break

            if not news_id_by_point:
                log.info("purge_orphans: no points to inspect")
                return stats

            # 2. Find which news_ids actually exist in Postgres (batched).
            news_ids = sorted({n for n in news_id_by_point.values() if n is not None})
            existing: set[str] = set()
            for i in range(0, len(news_ids), 500):
                chunk = news_ids[i : i + 500]
                rows = await conn.fetch(
                    "SELECT news_id FROM news_items WHERE news_id = ANY($1::text[])",
                    chunk,
                )
                existing.update(r["news_id"] for r in rows)

            # 3. Classify orphans.
            legacy_ids = [pid for pid, nid in news_id_by_point.items() if nid is None]
            missing_ids = [
                pid
                for pid, nid in news_id_by_point.items()
                if nid is not None and nid not in existing
            ]
            orphan_ids = legacy_ids + missing_ids
            stats["legacy_no_news_id"] = len(legacy_ids)
            stats["missing_from_db"] = len(missing_ids)
            log.info(
                "purge_orphans scanned=%d legacy_no_news_id=%d missing_from_db=%d total_orphans=%d",
                len(news_id_by_point),
                len(legacy_ids),
                len(missing_ids),
                len(orphan_ids),
            )

            # 4. Delete in batches.
            for i in range(0, len(orphan_ids), 1000):
                batch = orphan_ids[i : i + 1000]
                r = await client.post(
                    f"{qdrant_base}/collections/{collection}/points/delete",
                    json={"points": batch},
                )
                if r.status_code in (200, 201):
                    stats["points_deleted"] += len(batch)
                    log.info(
                        "purge_orphans_deleted batch=%d total_deleted=%d",
                        len(batch),
                        stats["points_deleted"],
                    )
                else:
                    stats["errors"] += 1
                    log.warning(
                        "qdrant_delete_failed status=%d body=%s", r.status_code, r.text[:300]
                    )

        await conn.execute("COMMIT")
    finally:
        await conn.close()
        lock.close()

    log.info(
        "purge_orphans complete: scanned=%d legacy_no_news_id=%d missing_from_db=%d deleted=%d errors=%d",
        stats["points_scanned"],
        stats["legacy_no_news_id"],
        stats["missing_from_db"],
        stats["points_deleted"],
        stats["errors"],
    )
    return stats
