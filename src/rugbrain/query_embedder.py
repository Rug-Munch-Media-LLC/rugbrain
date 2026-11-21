"""Canonical query embedding for search and eval.

This module is the single working query-embedding path:
Qwen3-Embedding-8B via ``rugbrain.embedder`` (DeepInfra canonical primary +
local llama.cpp :8004 fallback — same model, same 4096d space). One function,
no state, no stubs.

The ``crypto_embeddings_pkg`` singleton it replaced is a separate package
that is NOT reached from here; see that package's own config for its status.
"""

from __future__ import annotations

from typing import Any


async def embed_query(text: str) -> list[float]:
    """Embed one query string with the canonical Qwen3-Embedding-8B path."""
    from rugbrain.embedder import get_embedder

    return await get_embedder().embed_one(text)


class _CanonicalEmbedder:
    """Adapter for the retired ``crypto_embeddings`` embedder interface.

    Call sites across ``search/`` were written against an object with
    ``embed_query`` / ``embed_one`` / ``embed``; the legacy singleton that
    provided them is a stub. This adapter serves those methods from the one
    working path, so no call site needs rewriting.
    """

    async def embed_query(self, text: str) -> list[float]:
        return await embed_query(text)

    async def embed_one(self, text: str) -> list[float]:
        return await embed_query(text)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [await embed_query(text) for text in texts]

    async def search(
        self,
        query: str,
        collection: str,
        limit: int = 10,
        min_similarity: float = 0.0,
    ) -> list[dict[str, Any]]:
        """Real Qdrant vector search, so `dense_pillar`/`vector_lane` work.

        WHY (2026-11-21): this interface had no `search` implementation, so
        `dense_pillar._ann_fallback` swallowed the AttributeError and fell
        through to `embedder.search(...)` — which also did not exist — leaving
        evidence collection with ZERO hits on every call. The daily edition then
        reported `writer: unavailable` because it had no evidence to write from.

        Collections differ: some store a NAMED vector (`dense`, 4096d), others an
        unnamed default. Passing the wrong form raises Qdrant 400 "Wrong input",
        which is why a single search call cannot serve both. Try the named vector
        first, then the default.
        """
        from rugbrain.search.retriever import QDRANT_URL

        vec = await embed_query(query)
        try:
            from qdrant_client import AsyncQdrantClient

            client = AsyncQdrantClient(url=QDRANT_URL, timeout=15)
            try:
                for kwargs in await _vector_kwargs(client, collection, vec):
                    try:
                        res = await client.query_points(
                            collection_name=collection, limit=limit, **kwargs
                        )
                    except Exception:  # wrong vector form for this collection
                        continue
                    return [_hit(p) for p in res.points]
                return []
            finally:
                await client.close()
        except Exception:
            return []


async def get_embedder() -> _CanonicalEmbedder:
    """Async factory matching the legacy ``get_embedder()`` signature."""
    return _CanonicalEmbedder()


async def _vector_kwargs(client: Any, collection: str, vec: list[float]) -> list[dict[str, Any]]:
    """Query kwargs to try for *collection*, most likely form first.

    A collection either has ONE unnamed vector or a NAMED vector map. Sending the
    wrong form is a Qdrant 400 ("Wrong input"), not an empty result, so the shape
    has to be discovered rather than assumed. Reading the collection config is
    one cheap call and removes the guesswork.
    """
    try:
        info = await client.get_collection(collection)
        vectors = info.config.params.vectors
    except Exception:
        return [{"query": vec}]
    if isinstance(vectors, dict):
        # Named vectors: try each name.
        return [{"query": vec, "using": name} for name in vectors]
    return [{"query": vec}]


def _hit(point: Any) -> dict[str, Any]:
    """One Qdrant point in the dict shape the search lanes expect.

    ``metadata`` mirrors ``payload`` because callers disagree on the name:
    ``daily_rug_evidence.normalise_hit`` reads ``hit["metadata"]``, while the
    search lanes read ``hit["payload"]``. Publishing both means a hit is
    consumable by either without a translation step — the alternative is another
    silent zero.
    """
    payload = getattr(point, "payload", None) or {}
    return {
        "id": str(getattr(point, "id", "")),
        "score": float(getattr(point, "score", 0.0) or 0.0),
        "payload": payload,
        "metadata": payload,
        "content": str(payload.get("content") or ""),
    }


__all__ = ["embed_query", "get_embedder"]
