"""Dependency probes — Qdrant, Qdrant schema, Redis.

One job: answer "is this dependency healthy right now?" and return a bool (or
a small amount of measured data). Each probe is independently failure-tolerant
so a missing dependency never raises out of ``/health``.
"""

from __future__ import annotations

import logging
import os

import httpx

from rugbrain.app.health_state import STATE

logger = logging.getLogger(__name__)

#: Collections that must exist at the canonical production vector dimension.
CANONICAL_COLLECTIONS = ("news_v2", "rag_documents")


def _rest_url(base_url: str) -> str:
    """Map the gRPC port (6334) to the REST port (6333).

    QDRANT_URL is shared with the gRPC client, which defaults to 6334. An
    HTTP/1.1 GET against a gRPC-only listener is closed by the server, which
    httpx surfaces as an exception with an EMPTY ``str()`` — the previous
    ``logger.warning("... %s", exc)`` therefore logged nothing useful.
    """
    url = (base_url or "").rstrip("/")
    if url.endswith(":6334"):
        return url[: -len(":6334")] + ":6333"
    return url


async def probe_qdrant(base_url: str, timeout: float = 5.0) -> bool:  # noqa: ASYNC109
    """Return True when the Qdrant HTTP root answers 200."""
    url = _rest_url(base_url)
    try:
        async with httpx.AsyncClient(base_url=url, timeout=timeout) as client:
            r = await client.get("/")
        ok = r.status_code == 200
    except Exception as exc:
        logger.warning(
            "qdrant_probe failed url=%s error=%s (%s)",
            url,
            str(exc) or repr(exc),
            type(exc).__name__,
        )
        return False
    logger.info("qdrant_probe status=%s", "ok" if ok else "fail")
    return ok


async def probe_qdrant_schema(base_url: str, timeout: float = 3.0) -> bool:  # noqa: ASYNC109
    """Verify the live canonical collections use the production vector dim."""
    from rugbrain.dim_policy import COLLECTION_DIM
    from rugbrain.qdrant_store import dense_vector_dimensions

    try:
        async with httpx.AsyncClient(base_url=_rest_url(base_url), timeout=timeout) as client:
            for collection in CANONICAL_COLLECTIONS:
                response = await client.get(f"/collections/{collection}")
                if response.status_code != 200:
                    logger.warning(
                        "qdrant_schema_probe_failed collection=%s status=%d",
                        collection,
                        response.status_code,
                    )
                    return False
                params = response.json().get("result", {}).get("config", {}).get("params", {}) or {}
                dimensions = dense_vector_dimensions(params)
                if not dimensions or COLLECTION_DIM not in dimensions:
                    logger.error(
                        "qdrant_schema_incompatible collection=%s configured_dims=%s expected=%d",
                        collection,
                        sorted(dimensions),
                        COLLECTION_DIM,
                    )
                    return False
        return True
    except Exception as exc:
        logger.warning(
            "qdrant_schema_probe_failed url=%s error=%s (%s)",
            _rest_url(base_url),
            str(exc) or repr(exc),
            type(exc).__name__,
        )
        return False


async def probe_redis() -> bool:
    """Return True when Redis answers PING. Never raises."""
    import redis.asyncio as aioredis

    try:
        client = aioredis.Redis(
            host=STATE.get("redis_host") or "localhost",
            port=int(os.getenv("REDIS_PORT", "6379")),
            password=os.getenv("REDIS_PASSWORD", ""),
            decode_responses=True,
        )
        await client.ping()
        await client.close()
    except Exception as exc:
        logger.warning("redis_probe failed: %s", exc)
        return False
    logger.info("redis_probe status=ok")
    return True


async def redis_queue_depth() -> int:
    """Scanner->RAG ingest queue backlog. ``-1`` when it cannot be read."""
    import redis.asyncio as aioredis

    try:
        client = aioredis.Redis(
            host=STATE.get("redis_host") or "localhost",
            port=int(os.getenv("REDIS_PORT", "6379")),
            password=os.getenv("REDIS_PASSWORD", ""),
            decode_responses=True,
        )
        try:
            depth = int(await client.llen("rmi:rag:findings_queue") or 0)
        finally:
            await client.close()
        return depth
    except Exception:
        return -1


async def ensure_canonical_schema(base_url: str) -> bool:
    """Create the canonical collections at the production dim if absent."""
    from rugbrain.dim_policy import COLLECTION_DIM
    from rugbrain.qdrant_store import _ensure_collection

    try:
        schema_ok = True
        async with httpx.AsyncClient(base_url=base_url, timeout=5) as client:
            for collection in CANONICAL_COLLECTIONS:
                # Named, explicit creation opt-in: bootstrap genuinely
                # provisions these, but must say so now that the default
                # fails closed. The width is checked against the registry's
                # canonical lane, so this can never create a retired-width
                # fork.
                try:
                    ok = await _ensure_collection(
                        collection, COLLECTION_DIM, client, create_if_missing=True
                    )
                except Exception as exc:  # create policy refusal
                    logger.error(
                        "qdrant_canonical_collection_refused collection=%s dim=%d err=%s",
                        collection,
                        COLLECTION_DIM,
                        exc,
                    )
                    return False
                logger.info(
                    "qdrant_canonical_collection collection=%s dim=%d ok=%s",
                    collection,
                    COLLECTION_DIM,
                    ok,
                )
                schema_ok = schema_ok and ok
        return schema_ok
    except Exception as exc:
        logger.warning("qdrant_canonical_schema_check failed: %s", exc)
        return False
