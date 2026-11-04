"""
RAG Search — cross-encoder reranking (search lane).

Cross-encoder rerank step for retrieval: after candidate chunks are
retrieved, score each (query, chunk) pair with the hosted Qwen3-Reranker-8B
chain (siliconflow → openrouter → deepinfra, via ``rerank_lanes``) and keep
only the most relevant chunks before truncation. The local llama.cpp rerank
lanes were retired 2026-10-11 — there is no local fallback anymore.

Backend:
  * Qwen/Qwen3-Reranker-8B hosted by siliconflow.com, openrouter and
    DeepInfra — same model, three quotas (see ``rerank_lanes``). HTTP-only
    — no torch, no sentence-transformers, no local model weights.
  * Graceful no-op — if the reranker server is unreachable, documents are
    returned ordered by their original retrieval score, tagged
    ``rerank_method="none"``. Search never breaks because the reranker is
    unavailable.

This module owns the two mutable ledgers (the endpoint strain ledger and the
health cache) because tests mutate them by name on this module; they cannot
be re-exported by value. The instruction library and the score-scattering
helpers live in sibling modules.

Environment variables:
  - ``RERANK_MODEL_ID`` — hosted rerank model (default: Qwen/Qwen3-Reranker-8B)
  - ``RERANK_PROVIDER_ORDER`` — hosted rung order (siliconflow,openrouter,deepinfra)
  - ``RERANKER_ENABLED`` — set "false" to disable reranking entirely
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import defaultdict
from typing import Any, cast

import httpx

from rugbrain.rerank_endpoint import rerank_endpoint
from rugbrain.rerank_lanes import MODEL as RERANK_MODEL  # name of the served model
from rugbrain.rerank_lanes import hosted_enabled, hosted_rerank  # multi-provider chain (2026-11)
from rugbrain.search.rerank_instructions import apply_instruction, detect_vertical
from rugbrain.search.rerank_scores import (
    RERANK_TEXT_LIMIT,
    TOKEN_BUDGET_CAP,
    chunk_text,
    original_score,
    scatter,
    valid_docs,
)

logger = logging.getLogger(__name__)

# Private aliases kept for the tests (and any legacy caller) that reach for
# these by name on this module. Mutable state is NOT re-exported this way —
# the strain ledger and health cache below are the single copy.
_RERANK_TEXT_LIMIT = RERANK_TEXT_LIMIT
_TOKEN_BUDGET_CAP = TOKEN_BUDGET_CAP
_chunk_text = chunk_text

# retired 2026-10-11: the local :8003 llama.cpp rung is gone (8B-only directive)
RERANKER_URL = os.getenv("RERANKER_URL", "").rstrip("/")
RERANKER_TIMEOUT = float(os.getenv("RERANKER_TIMEOUT", "30"))
RERANKER_ENABLED = os.getenv("RERANKER_ENABLED", "true").lower() == "true"
# Provenance label = the lane that ACTUALLY answered + the model it served.
_RERANK_MODEL_LABEL = RERANK_MODEL.rsplit("/", 1)[-1].lower()
# Live-lane candidate cap + the local 8B fallback cap. The 0.6B speed
# tier these used to bound was retired 2026-08-29; its endpoint was removed
# 2026-09-14 (all rerank traffic is the 8B family now).
LIVE_CANDIDATE_CAP: int = int(os.getenv("RERANKER_LIVE_CANDIDATE_CAP", "40"))
DEEP_FALLBACK_CAP: int = int(os.getenv("RERANKER_DEEP_FALLBACK_CAP", "24"))
# Hosted (DeepInfra) live rung — replacement for the retired 0.6B speed tier
# as the interactive lane (2026-09-14; same 4B cross-encoder family, ~0.5-2s
# for a full pool vs 30s+ local on 2000-char docs).
HOSTED_TIMEOUT_S: float = float(os.getenv("RERANKER_HOSTED_TIMEOUT", "6.0"))
HOSTED_CANDIDATE_CAP: int = int(os.getenv("RERANKER_HOSTED_CAP", "40"))
# Sigmoid P(relevant) below this is confidently-irrelevant noise (Qwen3
# rerank scores are 0-1). Applied only when enough strong candidates remain.
_RERANK_NOISE_FLOOR = 0.10

__all__ = [
    "RERANKER_ENABLED",
    "RERANKER_TIMEOUT",
    "RERANKER_URL",
    "_RERANK_TEXT_LIMIT",
    "_TOKEN_BUDGET_CAP",
    "Reranker",
    "_chunk_text",
    "apply_instruction",
    "detect_vertical",
    "get_reranker",
    "original_score",
    "rerank_chunks",
]

# ── Endpoint strain ledger (mutable module state — stays here) ──────────
# A failing endpoint is skipped for _STRAIN_WINDOW_S after _STRAIN_THRESHOLD
# recent failures, so a down server costs one probe per window per URL
# instead of one per query.
_STRAIN_WINDOW_S: float = 120.0
_STRAIN_THRESHOLD: int = 3
_strain_failures: dict[str, list[float]] = defaultdict(list)

# Cache health so we don't hammer a down server.
_health: dict[str, Any] = {"ok": False, "last_check": 0.0}
_lock = asyncio.Lock()


def _is_strained(url: str) -> bool:
    """True when this endpoint recently failed repeatedly — skip it."""
    now = time.time()
    recent = [t for t in _strain_failures.get(url, []) if now - t < _STRAIN_WINDOW_S]
    _strain_failures[url] = recent
    return len(recent) >= _STRAIN_THRESHOLD


def _record_strain(url: str) -> None:
    _strain_failures[url].append(time.time())


def _clear_strain(url: str | None = None) -> None:
    if url is None:
        _strain_failures.clear()
    else:
        _strain_failures.pop(url, None)


async def _fast_health() -> bool:
    """Fast cached health check — avoids hammering a down server."""
    async with _lock:
        if _health["ok"] and (time.time() - _health["last_check"]) < 30:
            return True
        if not _health["ok"] and (time.time() - _health["last_check"]) < 60:
            return False
    return True  # Allow the actual request to probe


class Reranker:
    """Backward-compatible search-lane reranker facade.

    Wraps the self-hosted Qwen3-Reranker-8B HTTP endpoint. Kept for
    callers that import ``get_reranker`` from ``rugbrain.search.rerank``;
    new code should call :func:`rerank_chunks` directly.
    """

    def __init__(self, url: str | None = None):
        self._url = url or RERANKER_URL

    async def rerank(
        self,
        query: str,
        chunks: list[dict[str, Any]],
        top_k: int = 20,
    ) -> list[dict[str, Any]]:
        """Score chunks against query, return top-k with rerank metadata."""
        return await rerank_chunks(query, chunks, top_n=top_k, keep=top_k)

    async def score_candidates(
        self,
        query: str,
        candidates: list[dict[str, Any]],
    ) -> tuple[list[float], str]:
        """Score candidates without truncation (legacy API)."""
        return await _score_candidates(query, candidates)


async def get_reranker() -> Reranker:
    """Return a search-lane reranker instance (backward-compatible)."""
    return Reranker()


async def _post_rerank(
    url: str,
    query: str,
    docs: list[str],
    timeout: float,  # noqa: ASYNC109 — per-endpoint policy value
    model_label: str,
) -> list[dict[str, Any]] | None:
    """Single POST to a reranker endpoint. None on failure (strain recorded)."""
    if _is_strained(url):
        return None
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                rerank_endpoint(url),
                json={
                    "query": apply_instruction(query),
                    "documents": docs,
                    "top_n": len(docs),
                },
            )
            if resp.status_code != 200:
                logger.warning("reranker_status=%d url=%s", resp.status_code, url[:40])
                _record_strain(url)
                return None
            data = resp.json()
            results = data.get("results", [])
            _clear_strain(url)
            return cast("list[dict[str, Any]] | None", results)
    except (httpx.ConnectError, httpx.TimeoutException, httpx.RemoteProtocolError) as exc:
        logger.debug("reranker_unavailable url=%s: %s", url[:40], exc)
        _record_strain(url)
        return None


async def _hosted_scores(
    query: str,
    valid: list[tuple[int, str]],
    total: int,
) -> tuple[list[float], str] | None:
    """Hosted lane (siliconflow -> openrouter -> openrouter2 -> deepinfra).

    Candidate-capped; None when every rung is unavailable.
    """
    if not hosted_enabled():
        return None
    capped = valid[:HOSTED_CANDIDATE_CAP]
    results = await hosted_rerank(
        query, [t for _, t in capped], top_n=len(capped), timeout=HOSTED_TIMEOUT_S
    )
    if results is None:
        return None
    # The label must name the lane that answered: deepinfra is now the LAST
    # rung and usually contributes nothing, so a hardcoded prefix lied about
    # which provider produced the scores (and about which one to debug).
    lane = getattr(results, "lane", "") or "hosted"
    return scatter(results, capped, total), f"{lane}:{_RERANK_MODEL_LABEL}"


async def _score_candidates(
    query: str,
    candidates: list[dict[str, Any]],
    tier: str = "deep",
) -> tuple[list[float], str]:
    """Score candidate chunks against query via the Qwen3 reranker tiers.

    Both tiers use the same hosted 8B chain (the local 4B/0.6B ladders were
    removed 2026-10-11). Returns (scores, method).
    """
    if not RERANKER_ENABLED or not candidates:
        return [], "none"

    valid = valid_docs(candidates)
    if not valid:
        return [], "none"

    # 2026-10-11 (operator directive): 8B ONLY. The local llama.cpp :8003 lane
    # (the retired 4B/0.6B ladders) is TORCHED — both tiers now resolve through
    # the hosted multi-provider chain (rerank_lanes: siliconflow → openrouter →
    # deepinfra, all Qwen3-Reranker-8B). A dead provider costs a hop, not the
    # request; when every rung is down, rerank no-ops (search never breaks).
    hosted = await _hosted_scores(query, valid, len(candidates))
    if hosted is not None:
        return hosted
    # 2026-11-04 operator directive: with every hosted rung out of credit/keys,
    # a dead chain must fall through to the LOCAL lane rather than no-op. The
    # 2026-10-11 note above retired it for quality; that trade no longer exists
    # when the alternative is no rerank at all.
    local = await _local_scores(query, valid, len(candidates))
    if local is not None:
        return local
    return [], "none"


async def rerank_chunks(
    query: str,
    chunks: list[dict[str, Any]],
    top_n: int = 20,
    keep: int = 5,
    tier: str = "deep",
) -> list[dict[str, Any]]:
    """Re-rank `chunks` against `query`, keeping the best `keep`.

    A thin delegate. The pipeline lives in `rerank_pipeline`; the scorer is
    passed IN rather than imported, so `monkeypatch.setattr(rerank,
    "hosted_rerank", ...)` and `rerank.HOSTED_CANDIDATE_CAP = 5` still take
    effect through this module's namespace. Importing the scorer here instead
    would have frozen a copy at import time — the same "resolved once, then
    silently stale" class of bug this refactor is trying to remove.
    """
    from rugbrain.search.rerank_pipeline import rerank_chunks as _pipeline

    return await _pipeline(query, chunks, _score_candidates, top_n=top_n, keep=keep, tier=tier)


async def _local_scores(
    query: str,
    valid: list[tuple[int, str]],
    total: int,
) -> tuple[list[float], str] | None:
    """Local llama.cpp cross-encoder lane (RERANKER_URL), or None when unset."""
    import os

    if not os.getenv("RERANKER_URL", "").strip():
        return None
    from rugbrain.reranker import rerank as local_rerank

    capped = valid[:HOSTED_CANDIDATE_CAP]
    try:
        results = await local_rerank(query, [t for _, t in capped], top_k=len(capped))
    except Exception as exc:
        logger.warning("local_rerank_unavailable: %s", str(exc)[:120])
        return None
    if not results:
        return None
    return scatter(results, capped, total), f"local:{_RERANK_MODEL_LABEL}"
