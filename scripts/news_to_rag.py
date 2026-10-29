#!/usr/bin/env python3
"""News → Embed → Qdrant pipeline (RMI market-awareness RAG).

Reads `news_items` from Postgres (populated by rmi-backend RSS ingest),
chunks each article into 500-char sliding windows with 50-char overlap,
embeds every chunk with Qwen3-Embedding-8B (4096-dim) via the hosted lane,
and upserts the vectors into the Qdrant `news` collection with payload
metadata: title, source, url, published_at, category, sentiment.

The body of this job lives in `rugbrain.news_ingest_pipeline` (stages:
plan → work → embed → store) and `rugbrain.news_ingest_points` (payload
builders). This script owns only CLI parsing, connection resolution and the
Qdrant/embed transports, so `run()` below reads as the four stage names.

Tracking / idempotency:
  - `news_items.rag_embedding_id` is set to the deterministic Qdrant
    point UUID of the first chunk (uuid5 over `news:{news_id}:0`) once
    every chunk has been upserted, so the marker always references a real
    Qdrant point. Rows where `rag_embedding_id IS NULL` or
    `rag_embedding_id = news_id` (the old fake marker) are re-embedded.
  - Chunk point ids are deterministic uuid5s, so re-runs upsert in place
    (no duplicate points).

Qdrant named-vector support:
  The `news` collection is an alias of `news_v2`, which is configured
  with named vectors (`{"dense": ...}`) plus BM25 sparse. A bare vector
  upsert against a named-vector collection is silently accepted by Qdrant
  (HTTP 200) but the point is NOT stored. This script probes the
  collection config and sends the named `{"dense": ...}` vector format so
  points actually persist (matching rugbrain.qdrant_store behavior).

Bounded runs: by default each run embeds at most 300 articles
(newest-first) so the 15-minute cron makes steady progress without
overlapping the next run. A lockfile prevents concurrent executions.

Run (host or inside a container with Postgres/Qdrant/reachable):

    python3 scripts/news_to_rag.py --limit 300
    python3 scripts/news_to_rag.py --purge-orphans   # delete points with no news_items row

Env (defaults target the docker-compose service names):
  POSTGRES_HOST/POSTGRES_PORT/POSTGRES_USER/POSTGRES_PASSWORD/POSTGRES_DB
  QDRANT_URL   (default http://127.0.0.1:6334, falls back to 127.0.0.1)
  EMBEDDER_URL (default http://127.0.0.1:8004/v1, falls back to 127.0.0.1)
  RAG_EMBED_MODEL (default qwen3-embedding-8b)
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import logging
import os
import sys
import tempfile
from typing import Any

import asyncpg
import httpx

from rugbrain.news_ingest_identity import EventResolver
from rugbrain.news_ingest_pipeline import Pipeline, load_candidates

logger = logging.getLogger("news_to_rag")

EMBED_DIM = int(os.getenv("RAG_EMBED_DIM", "4096"))
QDRANT_COLLECTION = os.getenv("RAG_QDRANT_COLLECTION", "news_v2_8b")
LOCK_PATH = os.path.join(tempfile.gettempdir(), "news_to_rag.lock")
_named_cache: dict[str, bool] = {}


# ── URL resolution (docker names first, loopback fallback) ─────────────
def _resolve_base(name: str, primary: str, loopback: str) -> list[str]:
    candidates = [primary]
    # If the primary host is a docker service name, probe loopback too.
    # "0.0.0.0" here is a string comparison against candidate hostnames,
    # not a socket bind — B104 is a false positive.
    host = primary.split("//")[-1].split(":")[0]
    if host not in ("127.0.0.1", "localhost", "0.0.0.0"):  # noqa: S104  # nosec B104
        candidates.append(loopback)
    return candidates


# ── Qdrant REST helpers ────────────────────────────────────────────────
async def _ensure_collection(client: httpx.AsyncClient, base: str) -> bool:
    """Create the target collection (4096d Cosine) if missing. Idempotent."""
    r = await client.get(f"{base}/collections/{QDRANT_COLLECTION}")
    if r.status_code == 200:
        return True
    payload = {"vectors": {"size": EMBED_DIM, "distance": "Cosine"}}
    r = await client.put(f"{base}/collections/{QDRANT_COLLECTION}", json=payload)
    if r.status_code in (200, 201):
        logger.info("qdrant_collection_created collection=%s", QDRANT_COLLECTION)
        return True
    logger.warning("qdrant_collection_create_failed status=%d body=%s", r.status_code, r.text[:200])
    return False


async def _collection_uses_named_vectors(client: httpx.AsyncClient, base: str) -> bool:
    """Return True when the collection is configured with named vectors.

    Qdrant 1.18 silently drops (HTTP 200, no store) a bare-vector upsert
    against a named-vector collection such as ``news_v2``. Detect the
    ``dense`` key in the collection's vectors config
    so the caller sends the named vector format. Results are cached per
    run so we only probe once.
    """
    if _named_cache.get(QDRANT_COLLECTION) is not None:
        return _named_cache[QDRANT_COLLECTION]
    named = False
    try:
        r = await client.get(f"{base}/collections/{QDRANT_COLLECTION}")
        if r.status_code == 200:
            params = r.json().get("result", {}).get("config", {}).get("params", {}) or {}
            vectors = params.get("vectors")
            if isinstance(vectors, dict) and "dense" in vectors:
                named = True
            if params.get("sparse_vectors"):
                named = True
    except Exception as e:
        logger.debug("qdrant_named_probe_failed collection=%s err=%s", QDRANT_COLLECTION, e)
    _named_cache[QDRANT_COLLECTION] = named
    return named


async def _upsert_batch(client: httpx.AsyncClient, base: str, points: list[dict[str, Any]]) -> bool:
    if not points:
        return True
    named = await _collection_uses_named_vectors(client, base)
    payload_points = []
    for p in points:
        pp = dict(p)
        if named and isinstance(pp.get("vector"), list):
            # Send the named dense format — a bare vector is silently
            # dropped (HTTP 200 but point not stored) by Qdrant against
            # named-vector collections.
            pp["vector"] = {"dense": pp["vector"]}
        payload_points.append(pp)
    r = await client.put(
        f"{base}/collections/{QDRANT_COLLECTION}/points",
        json={"points": payload_points},
    )
    if r.status_code not in (200, 201):
        logger.warning("qdrant_upsert_failed status=%d body=%s", r.status_code, r.text[:300])
        return False
    return True


# ── Qwen3 embed helpers ─────────────────────────────────────────────
async def _embed_batch(
    client: httpx.AsyncClient, _base: str, _model: str, texts: list[str]
) -> list[list[float]] | None:
    """Embed chunks on the corpus lane chain (see ``scripts/embed_lane.py``).

    Delegated, not duplicated: this function used to carry its own copy of the
    HTTP call, so a lane fix in ``embed_lane`` did not reach the news path and
    a 401/402 here could not be told apart from a slow run. One chain, one
    4096-d contract, one failure counter.

    Returns ``None`` when the batch could not be embedded (the caller skips the
    article). Raises ``EmbedLaneExhausted`` when NO lane produced vectors —
    that abort is deliberate: it is what makes the refresh job exit non-zero
    instead of reporting a clean sweep that stored nothing.
    """
    if not texts:
        return []
    from embed_lane import embed_batch as _lane_embed_batch

    vectors = await _lane_embed_batch(list(texts), client=client)
    if any(v is None for v in vectors):
        logger.warning(
            "_embed_partial none=%d want=%d", sum(v is None for v in vectors), len(texts)
        )
        return None
    return vectors  # type: ignore[return-value]


# ── Main pipeline ──────────────────────────────────────────────────────
async def _resolve_and_connect() -> tuple[asyncpg.Connection, str, str]:
    pg_host = os.getenv("POSTGRES_HOST", "localhost")
    pg_port = int(os.getenv("POSTGRES_PORT", "5432"))
    pg_user = os.getenv("POSTGRES_USER", "rmi")
    pg_pass = os.getenv("POSTGRES_PASSWORD", "")
    pg_db = os.getenv("POSTGRES_DB", "rmi")

    qdrant_candidates = _resolve_base(
        "qdrant",
        os.getenv("QDRANT_URL", "http://127.0.0.1:6334"),
        "http://127.0.0.1:6334",
    )
    _candidates = _resolve_base(
        "",
        os.getenv("EMBEDDER_URL", os.getenv("QWEN_EMBED_URL", "http://127.0.0.1:8004/v1")),
        "http://127.0.0.1:8004/v1",
    )

    # Postgres: try configured host, then loopback
    pg_hosts = [pg_host]
    if pg_host not in ("127.0.0.1", "localhost"):
        pg_hosts.append("127.0.0.1")

    conn = None
    last_err: Exception | None = None
    for host in pg_hosts:
        try:
            conn = await asyncpg.connect(
                host=host,
                port=pg_port,
                user=pg_user,
                password=pg_pass,
                database=pg_db,
                timeout=8,
            )
            break
        except (OSError, asyncpg.PostgresError) as e:
            last_err = e
            logger.debug("pg_connect_failed host=%s err=%s", host, e)
    if conn is None:
        raise RuntimeError(f"postgres_unreachable: {last_err}")

    return conn, qdrant_candidates[0], _candidates[0]


async def purge_orphans() -> dict[str, Any]:
    """Purge news points with no ``news_items`` row.

    Delegated to ``rugbrain.news_purge`` — the block lived here and made this
    script 690 lines; the migration is mechanical (same lockfile, same
    explicit-id deletes) and keeps this file shrink-only.
    """
    from rugbrain.news_purge import purge_orphans as _purge

    return await _purge(_resolve_and_connect, QDRANT_COLLECTION, LOCK_PATH)


def _new_stats() -> dict[str, Any]:
    """Per-run counters. ``skipped_*`` keys appear only when they fire."""
    return {
        "articles_scanned": 0,
        "articles_embedded": 0,
        "chunks_embedded": 0,
        "points_upserted": 0,
        "errors": 0,
    }


async def _acquire_lock() -> Any | None:
    """Exclusive non-blocking lockfile, or ``None`` when another run holds it."""
    lock = await asyncio.to_thread(open, LOCK_PATH, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    return lock


async def run(
    limit: int,
    max_chunks: int,
    embed_model: str,
    newest_first: bool = True,
    shard: int = 0,
    shards: int = 0,
) -> dict[str, Any]:
    """One ingest run: plan → work → embed → store.

    Each stage owns one decision, and the order is load-bearing: ``plan``
    applies the content gate before anything is embedded (chrome must never
    cost an embed call or a Qdrant point), ``work`` flattens to
    (article, chunk_idx, chunk, vector), ``embed`` batches across articles and
    ``store`` resolves the event id, builds the points and upserts.
    """
    lock = await _acquire_lock()
    if lock is None:
        logger.warning("lock_held_skipping (another news_to_rag run in progress)")
        return {"status": "skipped", "reason": "lock_held"}

    conn, qdrant_base, base = await _resolve_and_connect()
    logger.info("connected pg=ok qdrant=%s =%s", qdrant_base, base)
    stats = _new_stats()

    try:
        rows = await load_candidates(conn, limit, newest_first, shard, shards)
        stats["articles_scanned"] = len(rows)
        logger.info("candidate_articles=%d limit=%d", len(rows), limit)
        if rows:
            async with httpx.AsyncClient(timeout=60.0) as client:
                if not await _ensure_collection(client, qdrant_base):
                    raise RuntimeError("qdrant_collection_unavailable")
                pipeline = Pipeline(
                    conn=conn,
                    client=client,
                    base=qdrant_base,
                    collection=QDRANT_COLLECTION,
                    stats=stats,
                    resolver=EventResolver(),
                )
                articles = await pipeline.plan(rows, max_chunks)
                work = pipeline.work(articles)
                await pipeline.embed(work, embed_model, _embed_batch)
                await pipeline.store(articles, work, _upsert_batch)
        await conn.execute("COMMIT")
    finally:
        await conn.close()
        lock.close()

    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="News → embed → Qdrant pipeline")
    parser.add_argument(
        "--limit",
        type=int,
        default=int(os.getenv("NEWS_TO_RAG_LIMIT", "300")),
        help="max articles per run (default 300; 0 = unlimited)",
    )
    parser.add_argument(
        "--max-chunks",
        type=int,
        default=int(os.getenv("NEWS_TO_RAG_MAX_CHUNKS", "4096")),
        help="max chunks per run (default 4096; 0 = unlimited)",
    )
    parser.add_argument("--shard", type=int, default=0, help="0-based shard index")
    parser.add_argument("--shards", type=int, default=0, help="shard count (0/1 = no sharding)")
    parser.add_argument("--model", default=os.getenv("RAG_EMBED_MODEL", "qwen3-embedding-8b"))
    parser.add_argument(
        "--oldest-first",
        action="store_true",
        help="embed oldest articles first (default is newest-first)",
    )
    parser.add_argument(
        "--purge-orphans",
        action="store_true",
        help=(
            "delete news_v2 points that have no corresponding news_items row "
            "(legacy no-news_id points + news_id missing from Postgres); "
            "skips the embed pipeline entirely"
        ),
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    limit = args.limit if args.limit > 0 else 100_000
    max_chunks = args.max_chunks if args.max_chunks > 0 else 10_000_000

    try:
        if args.purge_orphans:
            stats = asyncio.run(purge_orphans())
        else:
            stats = asyncio.run(
                run(
                    limit,
                    max_chunks,
                    args.model,
                    newest_first=not args.oldest_first,
                    shard=args.shard,
                    shards=args.shards,
                )
            )
    except Exception as e:  # surface cleanly to cron/journald
        logger.error("news_to_rag_failed err=%s", e)
        sys.exit(1)

    print(json.dumps({"status": "ok", **stats}, indent=2, default=str))


if __name__ == "__main__":
    main()
