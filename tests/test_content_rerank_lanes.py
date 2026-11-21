"""Content-pipeline rerank: local 8B lane, hosted rung, fail-open.

Regression target (2026-10-24): ``search.rerank_pipeline.tag_unreranked``
returns stories WITHOUT ``rerank_score`` when no reranker answered, and the
content pipeline's score filter then dropped every story — a rerank outage
silently published nothing. Fail-open must return the retrieval order, tagged
with the reason.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from rugbrain import content_rerank

# 2026-11-20: this module can reach a network (it imports a network client and
# neither mocks the transport nor uses an in-process ASGI/WSGI one). `live` is in
# the repo's addopts exclusion, so it does not run in the default local selection —
# which is the point: a test that needs the outside world must not make a developer
# run depend on it. Marked in ONE place, at module level.
pytestmark = pytest.mark.live


def _story(idx: int, score: float, content: str = "") -> dict[str, Any]:
    return {
        "id": f"p{idx}",
        "title": f"story {idx}",
        "content": content or f"body {idx}",
        "severity": "high",
        "source": "news_v2",
        "url": f"https://example.test/{idx}",
        "importance": 0.5,
        "score": score,
    }


@pytest.mark.asyncio
async def test_hosted_8b_orders_and_labels_its_lane(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hosted 8B is the ONLY ordering lane (no 0.6B, no :8003).

    2026-11-21: the 0.6B local lane and the retired :8003 default were removed
    because a 0.6B score is not comparable to an 8B one (EMBEDDING-CONTRACT).
    This pins the contract: the method label names the hosted lane, and the
    on-intent story outranks the off-topic one.
    """
    monkeypatch.setattr(content_rerank, "_hosted_scores", _hosted_answer)
    stories = [_story(0, 0.9, "off-topic market recap"), _story(1, 0.2, "exploit drained 4M")]

    out = await content_rerank.rerank_stories(stories, keep=2)

    assert [s["id"] for s in out] == ["p1"], "off-topic story must be below the floor"
    assert out[0]["rerank_score"] == pytest.approx(0.91)
    assert out[0]["rerank_method"] == "hosted:test-lane:qwen3-reranker-8b"
    assert "8003" not in out[0]["rerank_method"]
    assert "8030" not in out[0]["rerank_method"]


@pytest.mark.asyncio
async def test_fail_open_returns_retrieval_order_with_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No reranker anywhere → never an empty list, always a reason."""
    monkeypatch.setattr(content_rerank, "_hosted_scores", _hosted_none)

    out = await content_rerank.rerank_stories(
        [_story(0, 0.2), _story(1, 0.8), _story(2, 0.5)], keep=2
    )

    assert [s["id"] for s in out] == ["p1", "p2"], "retrieval order, not empty"
    assert all(s["rerank_method"] == "none" for s in out)
    assert all("rerank_unavailable" in s["rerank_reason"] for s in out)


async def _hosted_none(*a: Any, **kw: Any) -> None:
    return None


@pytest.mark.asyncio
async def test_hosted_rung_orders_the_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ordering only: both stories clear the floor, p1 must lead."""
    monkeypatch.setattr(content_rerank, "_hosted_scores", _hosted_answer_both)

    out = await content_rerank.rerank_stories([_story(0, 0.2), _story(1, 0.8)], keep=2)

    assert [s["id"] for s in out] == ["p1", "p0"]
    assert out[0]["rerank_method"] == "hosted:test-lane:qwen3-reranker-8b"


async def _hosted_answer(
    intent: str, candidates: list[dict[str, Any]], pool: int
) -> tuple[list[tuple[dict[str, Any], float]], str]:
    pairs = [(c, 0.91 if c["id"] == "p1" else 0.0002) for c in candidates]
    return pairs, "hosted:test-lane:qwen3-reranker-8b"


async def _hosted_answer_both(
    intent: str, candidates: list[dict[str, Any]], pool: int
) -> tuple[list[tuple[dict[str, Any], float]], str]:
    pairs = [(c, 0.9 if c["id"] == "p1" else 0.5) for c in candidates]
    return pairs, "hosted:test-lane:qwen3-reranker-8b"


async def _hosted_answer_low(
    intent: str, candidates: list[dict[str, Any]], pool: int
) -> tuple[list[tuple[dict[str, Any], float]], str]:
    pairs = [(c, 0.0005) for c in candidates]
    return pairs, "hosted:test-lane:qwen3-reranker-8b"


@pytest.mark.asyncio
async def test_all_below_floor_is_not_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(content_rerank, "_hosted_scores", _hosted_answer_low)

    out = await content_rerank.rerank_stories([_story(0, 0.9), _story(1, 0.8)])

    assert out == [], "an answered-but-irrelevant pool is honestly empty"


@pytest.mark.asyncio
async def test_empty_input_short_circuits() -> None:
    assert await content_rerank.rerank_stories([]) == []
