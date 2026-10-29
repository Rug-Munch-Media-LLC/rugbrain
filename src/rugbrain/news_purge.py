"""Purge Qdrant news points whose Postgres row is gone (orphan cleanup).

Split out of ``scripts/news_to_rag.py``: the script was 690 lines and
shrink-only, and this was the one self-contained block inside it. Same
behaviour, same lockfile protocol, one caller.

Two orphan classes are removed:
  1. Legacy "story aggregation" points that carry no ``metadata.news_id`` at
     all (pre-pipeline schema).
  2. Points whose ``metadata.news_id`` no longer exists in Postgres
     ``news_items`` (rows pruned/never committed).

The phases are separate functions on purpose: :func:`_scan_news_ids` only
reads, :func:`_classify` only decides, and :func:`_delete_ids` is the single
destructive step — small enough to review on its own. Deleting by explicit id
list only — never ``delete by filter`` before a write, and never
``delete_collection`` on a live name.
"""

from __future__ import annotations

import asyncio
import fcntl
import logging
from typing import Any

import httpx

log = logging.getLogger("news_purge")

__all__ = ["purge_orphans"]


async def _acquire_lock(lock_path: str) -> Any | None:
    """Exclusive non-blocking lockfile shared with the ingest run, or None."""
    lock = await asyncio.to_thread(open, lock_path, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    return lock


async def _scan_news_ids(
    client: httpx.AsyncClient, base: str, collection: str, stats: dict[str, Any]
) -> dict[str, str | None]:
    """Scroll every point id → its ``metadata.news_id`` (payload only, no vectors)."""
    by_point: dict[str, str | None] = {}
    next_offset: object = None
    while True:
        body: dict[str, Any] = {
            "limit": 1000,
            "with_payload": ["metadata"],
            "with_vector": False,
        }
        if next_offset is not None:
            body["offset"] = next_offset
        r = await client.post(f"{base}/collections/{collection}/points/scroll", json=body)
        if r.status_code != 200:
            stats["errors"] += 1
            log.warning("qdrant_scroll_failed status=%d body=%s", r.status_code, r.text[:300])
            break
        result = r.json().get("result", {})
        points = result.get("points", [])
        stats["points_scanned"] += len(points)
        for point in points:
            metadata = (point.get("payload") or {}).get("metadata") or {}
            news_id = metadata.get("news_id")
            by_point[str(point["id"])] = news_id if isinstance(news_id, str) else None
        next_offset = result.get("next_page_offset")
        if not points or next_offset is None:
            break
    return by_point


async def _existing_news_ids(conn: Any, news_ids: list[str]) -> set[str]:
    """Which of these news_ids still exist in Postgres (batched query)."""
    existing: set[str] = set()
    for i in range(0, len(news_ids), 500):
        rows = await conn.fetch(
            "SELECT news_id FROM news_items WHERE news_id = ANY($1::text[])",
            news_ids[i : i + 500],
        )
        existing.update(r["news_id"] for r in rows)
    return existing


def _classify(by_point: dict[str, str | None], existing: set[str]) -> tuple[list[str], list[str]]:
    """(ids with no news_id at all, ids whose news_id is gone from Postgres)."""
    legacy = [pid for pid, nid in by_point.items() if nid is None]
    missing = [pid for pid, nid in by_point.items() if nid is not None and nid not in existing]
    return legacy, missing


async def _delete_ids(
    client: httpx.AsyncClient,
    base: str,
    collection: str,
    point_ids: list[str],
    stats: dict[str, Any],
) -> None:
    """THE destructive step: delete by explicit id list, in batches."""
    for i in range(0, len(point_ids), 1000):
        batch = point_ids[i : i + 1000]
        r = await client.post(
            f"{base}/collections/{collection}/points/delete",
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
            log.warning("qdrant_delete_failed status=%d body=%s", r.status_code, r.text[:300])


async def purge_orphans(
    resolve_connect: Any,
    collection: str,
    lock_path: str,
) -> dict[str, Any]:
    """Delete Qdrant news points whose ``news_items`` row is gone.

    Runs under the same lockfile as the ingest pipeline so a purge never
    races an embed run. Delete the explicit ids :func:`_classify` returned —
    never a filter, never the collection.
    """
    lock = await _acquire_lock(lock_path)
    if lock is None:
        log.warning("lock_held_skipping (another news_to_rag run in progress)")
        return {"status": "skipped", "reason": "lock_held"}

    conn, qdrant_base, _base = await resolve_connect()
    stats: dict[str, Any] = {
        "points_scanned": 0,
        "legacy_no_news_id": 0,
        "missing_from_db": 0,
        "points_deleted": 0,
        "errors": 0,
    }

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            by_point = await _scan_news_ids(client, qdrant_base, collection, stats)
            if not by_point:
                log.info("purge_orphans: no points to inspect")
                return stats
            news_ids = sorted({n for n in by_point.values() if n is not None})
            legacy, missing = _classify(by_point, await _existing_news_ids(conn, news_ids))
            stats["legacy_no_news_id"] = len(legacy)
            stats["missing_from_db"] = len(missing)
            log.info(
                "purge_orphans scanned=%d legacy_no_news_id=%d missing_from_db=%d total_orphans=%d",
                len(by_point),
                len(legacy),
                len(missing),
                len(legacy) + len(missing),
            )
            await _delete_ids(client, qdrant_base, collection, legacy + missing, stats)
        await conn.execute("COMMIT")
    finally:
        await conn.close()
        lock.close()

    log.info(
        "purge_orphans complete: scanned=%d legacy_no_news_id=%d missing_from_db=%d "
        "deleted=%d errors=%d",
        stats["points_scanned"],
        stats["legacy_no_news_id"],
        stats["missing_from_db"],
        stats["points_deleted"],
        stats["errors"],
    )
    return stats
