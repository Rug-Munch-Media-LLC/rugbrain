"""Rerank content candidates before they become a post.

`content_candidates.recent_stories` fetches by vector similarity with a
deliberately low floor (``min_similarity=0.15``) so a quiet cycle still returns
something; the cross-encoder is the triage that makes that floor safe.

**One lane, 8B only.** ``search.rerank.rerank_chunks`` runs the hosted
Qwen3-Reranker-8B chain (siliconflow → openrouter → deepinfra). Per
``fleet/EMBEDDING-CONTRACT.md`` a 0.6B cross-encoder is NOT corpus-valid: its
scores are not comparable to the 8B head, so no 0.6B lane is used here at all.
That contract is why the retired ``:8003`` default and the ``:8030`` 0.6B
fallback were both removed (2026-11-21) — mixing widths makes the ranking
uncomparable and un-auditable.

**Fail-open, with a reason.** A reranker outage must not silence the channel:
every returned story carries ``rerank_method`` and ``rerank_reason``.
``search.rerank_pipeline.tag_unreranked`` returns stories WITHOUT a
``rerank_score`` on the degrade path, so a caller that only reads scores drops
every story and posts nothing — the bug this module guards against.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

#: One standing editorial query, so a score means the same thing run to run.
EDITORIAL_INTENT = "security exploit hack rug pull scam alert important development"

#: Cross-encode only the strongest candidates; beyond this the gain is noise.
CANDIDATE_POOL = 30

DEFAULT_KEEP = 8  #: stories a post is built from

#: Below this score a candidate is off-topic for the channel and dropped, so
#: Below this score a candidate is off-topic for the channel and dropped, so
#: padding never fills the quota.
#:
#: 2026-11-21: re-measured on the hosted 8B lane (the old 0.15 was calibrated on
#: the retired :8003 0.6B-class lane and does not transfer). A fully on-intent
#: exploit story scores ~0.0105 while an off-topic market recap scores ~3e-05 —
#: a 350x gap. A floor of 0.15 therefore dropped EVERYTHING and the channel went
#: silent, which is the "green pipeline, zero output" failure. The floor is now
#: an absolute relevance cut at 0.001: on-intent passes, off-topic does not.
MIN_RELEVANCE = 0.001

#: The hosted 8B chain owns ordering; see ``search.rerank``. There is no local
#: lane: a 0.6B score is not comparable to an 8B one, so it is not used.
MAX_DOC_CHARS = 2000  #: the hosted 8B lane's document budget


def _original_score(story: dict[str, Any]) -> float:
    """Retrieval score, used to bound the pool and as the fallback order."""
    for key in ("score", "similarity", "rrf_score", "rerank_score"):
        value = story.get(key)
        if isinstance(value, (int, float)):
            return float(value)
    return 0.0


def _doc_text(story: dict[str, Any]) -> str:
    """Text the cross-encoder sees: title first, then content."""
    title = str(story.get("title") or "").strip()
    body = str(story.get("content") or "").strip()
    return f"{title}\n{body}".strip()[:MAX_DOC_CHARS]


async def _hosted_scores(
    intent: str, candidates: list[dict[str, Any]], pool: int
) -> tuple[list[tuple[dict[str, Any], float]], str] | None:
    """Second rung: the shared hosted rerank chain. None when it no-ops."""
    try:
        from rugbrain.search.rerank import rerank_chunks  # local import: cycle

        reranked = await rerank_chunks(intent, candidates, top_n=pool, keep=pool, tier="fast")
    except Exception as exc:  # transport/chain failure degrades, never raises
        logger.warning("content_rerank_hosted_unavailable: %s", str(exc)[:120])
        return None
    pairs = [
        (story, float(story["rerank_score"]))
        for story in reranked
        if isinstance(story.get("rerank_score"), (int, float))
    ]
    if not pairs:
        return None
    method = str(reranked[0].get("rerank_method") or "hosted")
    return pairs, f"hosted:{method}"


def _fail_open(candidates: list[dict[str, Any]], keep: int, reason: str) -> list[dict[str, Any]]:
    """Retrieval order, tagged. Never empty for a non-empty pool."""
    logger.warning("content_rerank_degraded reason=%s pool=%d", reason, len(candidates))
    out: list[dict[str, Any]] = []
    for story in sorted(candidates, key=_original_score, reverse=True)[:keep]:
        entry = dict(story)
        entry["rerank_method"] = "none"
        entry["rerank_reason"] = reason
        out.append(entry)
    return out


async def rerank_stories(
    stories: list[dict[str, Any]],
    *,
    intent: str = EDITORIAL_INTENT,
    keep: int = DEFAULT_KEEP,
    pool: int = CANDIDATE_POOL,
    min_relevance: float = MIN_RELEVANCE,
) -> list[dict[str, Any]]:
    """Order `stories` by editorial relevance, best first, capped at `keep`.

    The hosted Qwen3-Reranker-8B chain owns ordering; retrieval order is the
    fail-open fallback. Every story names the lane that ordered it
    (`rerank_method`) and, when no cross-encoder ran, why (`rerank_reason`).
    If the reranker answered and every candidate is below `min_relevance`, an
    empty list is the honest answer.
    """
    if not stories:
        return []
    candidates = sorted(stories, key=_original_score, reverse=True)[:pool]

    # 8B only (EMBEDDING-CONTRACT): no 0.6B lane, no width mixing.
    scored = await _hosted_scores(intent, candidates, pool)
    if scored is None:
        return _fail_open(candidates, keep, "rerank_unavailable:hosted-8b")

    pairs, method = scored
    ordered = sorted(pairs, key=lambda pair: pair[1], reverse=True)
    kept = [(s, sc) for s, sc in ordered if sc >= min_relevance]
    if not kept:
        logger.info(
            "content_rerank_all_below_floor count=%d floor=%.2f method=%s",
            len(pairs),
            min_relevance,
            method,
        )
        return []
    out: list[dict[str, Any]] = []
    for story, score in kept[:keep]:
        entry = dict(story)
        entry["rerank_score"] = round(score, 6)
        entry["rerank_method"] = method
        out.append(entry)
    logger.info(
        "content_rerank_ok method=%s pool=%d kept=%d top=%.4f",
        method,
        len(candidates),
        len(out),
        kept[0][1],
    )
    return out
