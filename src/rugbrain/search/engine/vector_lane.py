"""
RAG Search Engine — dense vector lane.

Single-collection semantic search (FAISS ANN with brute-force fallback),
ANN result enrichment from Redis, and the semantic-cache read/write path.
"""

import json
import logging
import time
from dataclasses import dataclass
from typing import Any, cast

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _VectorQuery:
    """One vector search request, so helpers stay under the parameter ceiling."""

    query: str
    collection: str
    query_vec: list[float]
    limit: int
    min_similarity: float
    content_limit: int


async def _cache_lookup(query_vec: list[float], query: str) -> list[dict[str, Any]] | None:
    """Cached results for this vector, or None on a miss or an inert cache.

    Extracted so ``search_similar`` reads as a sequence of stages; the cache
    being absent is a normal state, never an error.
    """
    try:
        from rugbrain.compat import get_semantic_cache

        cached = await get_semantic_cache().check(query_vec)
        if cached is not None:
            logger.info("Semantic cache hit for query: %s", query[:60])
            return list(cached)
    except Exception as e:
        logger.debug("Semantic cache check skipped: %s", e)
    return None


async def _ann_or_bruteforce(
    embedder: Any, req: _VectorQuery
) -> list[dict[str, Any]]:
    """ANN index results, falling back to the brute-force embedder search.

    A hit that already carries its payload is kept as-is: enriching it would
    replace the `story` block (and its citations) with whatever Redis holds under
    a different shape — measured 2026-11-21, news_v2 hits lost `story` to
    enrichment so every story looked uncitable. Only hits with neither a body nor
    a story are enriched.
    """
    try:
        from rugbrain.compat import get_ann_index

        ann = get_ann_index()
        if not ann.is_built(req.collection):
            logger.info("FAISS not built for %s, using brute-force fallback", req.collection)
            return await _bruteforce(embedder, req)
        ann_results = await ann.search(
            query_embedding=req.query_vec,
            collection=req.collection,
            limit=req.limit,
            min_similarity=req.min_similarity,
        )
        if not ann_results:
            return []
        needs_enrich = [r for r in ann_results if not _has_body(r) and not _has_story(r)]
        enriched = (
            await _enrich_ann_results(req.collection, needs_enrich, content_limit=req.content_limit)
            if needs_enrich
            else []
        )
        return [r for r in ann_results if _has_body(r) or _has_story(r)] + enriched
    except Exception as e:
        logger.warning("ANN/pgvector search failed, falling back to brute-force: %s", e)
        return await _bruteforce(embedder, req)


async def _bruteforce(embedder: Any, req: _VectorQuery) -> list[dict[str, Any]]:
    """The embedder's own Qdrant query — the path that actually resolves names."""
    return await embedder.search(
        query=req.query,
        collection=req.collection,
        limit=req.limit,
        min_similarity=req.min_similarity,
    )


async def search_similar(
    query: str,
    collection: str = "wallet_profiles",
    limit: int = 10,
    min_similarity: float = 0.0,
    content_limit: int = 500,
) -> list[dict[str, Any]]:
    """
    Semantic search across any collection.
    Uses FAISS ANN index for fast fallback, with semantic cache.

    ``collection`` may be a BASE name. It is resolved here to the ``_8b`` twin
    the serving lane populates, because ``resolve_search_collections`` already
    resolves and this is the last point before the collection name reaches the
    embedder and the index. Resolution is idempotent, so a caller that resolved
    earlier is unaffected. The semantic cache is keyed on the RESOLVED name —
    cache hits must never return rows from the retired 2560 generation under a
    name that now means 4096.

    ``content_limit`` caps per-result content (see ``_enrich_ann_results``).
    """
    t0 = time.time()

    from rugbrain.search import engine as _e
    from rugbrain.search.lane_targets import resolve_search_collection

    collection = resolve_search_collection(collection) or collection

    embedder = await _e.get_embedder()
    query_vec = await embedder.embed_query(query)

    # 1. Check semantic cache
    cached = await _cache_lookup(query_vec, query)
    cache_hit = cached is not None
    if cached is not None:
        return cast(list[dict[str, Any]], cached)

    # 2. ANN index search, else brute force
    req = _VectorQuery(
        query=query,
        collection=collection,
        query_vec=query_vec,
        limit=limit,
        min_similarity=min_similarity,
        content_limit=content_limit,
    )
    results = await _ann_or_bruteforce(embedder, req)

    # 3. Store in semantic cache
    if results:
        try:
            from rugbrain.compat import get_semantic_cache  # external dependency

            cache = get_semantic_cache()
            await cache.store(query_vec, results)
        except Exception as e:
            logger.debug("Semantic cache store skipped: %s", e)

    # Apply temporal decay weighting (boost recent content)
    if results:
        try:
            from rugbrain.search.temporal_decay import apply_temporal_decay

            results = apply_temporal_decay(results)
        except Exception as exc:
            logger.debug("temporal decay skipped: %s", exc)

    # Trace observability
    try:
        from rugbrain.observability import trace_retrieval  # external dependency

        trace_retrieval((time.time() - t0) * 1000, collection, len(results), cache_hit=cache_hit)
    except Exception:
        logger.warning("swallowed exception", exc_info=True)

    return results


def _has_body(hit: dict[str, Any]) -> bool:
    """True when the hit already carries renderable text."""
    payload = hit.get("payload") or {}
    return bool(str(payload.get("content") or hit.get("content") or "").strip())


def _has_story(hit: dict[str, Any]) -> bool:
    """True when the hit carries the news_v2 `story` block (its citations)."""
    payload = hit.get("payload") or {}
    return isinstance(payload.get("story"), dict)


async def _enrich_ann_results(
    collection: str,
    ann_results: list[dict[str, Any]],
    content_limit: int = 500,
) -> list[dict[str, Any]]:
    """
    Given ANN results (id + similarity), fetch full documents from Redis
    and merge the content/metadata.

    ``content_limit`` caps how much content is returned per result; code-intent
    queries pass a larger cap so fenced code blocks are not truncated mid-block.
    """
    if not ann_results:
        return []

    from rugbrain.search import engine as _e
    from rugbrain.search.lane_targets import redis_content_collection

    # Redis content keys are written by ingest under the BASE collection name.
    # `collection` here may already be lane-resolved (`*_8b`); strip the suffix
    # so the enrichment finds the doc body instead of returning a bare hit.
    key_coll = redis_content_collection(collection) or collection
    r = await _e._get_redis()
    pipe = r.pipeline()
    for ar in ann_results:
        pipe.get(f"rag:{key_coll}:{ar['id']}")

    raw_docs = await pipe.execute()
    enriched = []
    for ar, data in zip(ann_results, raw_docs, strict=False):
        if not data:
            enriched.append(ar)
            continue
        try:
            doc = json.loads(data)
            enriched.append(
                {
                    "id": doc.get("id", ar["id"]),
                    "similarity": ar["similarity"],
                    "content": doc.get("content", "")[:content_limit],
                    "metadata": doc.get("metadata", {}),
                    "model": doc.get("model", ""),
                    "collection": doc.get("collection", collection),
                }
            )
        except json.JSONDecodeError:
            logger.debug("vector_lane: unparseable doc json for %s", ar.get("id"))
            enriched.append(ar)

    return enriched
