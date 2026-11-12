"""Tests for real-time news story updates (rugbrain.newsflow.realtime)."""

from __future__ import annotations

import asyncio
import importlib as _il
from typing import Any

import pytest

news_realtime = _il.import_module("rugbrain.newsflow.realtime")

mod = news_realtime
nrt = news_realtime
from rugbrain.newsflow.clustering import Story, StorySource

# ── publish_story_update ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_publish_story_update_success(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Publishes the story payload on the news.story.updated subject."""

    class FakeBus:
        def __init__(self, subject: Any = None) -> None:
            self.subject = subject
            self.payload = None

        async def connect(self) -> str:
            return "redis"

        async def publish_payload(self, payload: Any) -> bool:
            self.payload = payload
            return True

        async def close(self) -> None:
            return None

    captured: dict[str, Any] = {}
    import rugbrain.alerts as alerts

    class FakeAlertBus(FakeBus):
        def __init__(self, subject: Any = None) -> None:
            super().__init__(subject=subject)
            captured["subject"] = subject

    monkeypatch.setattr(alerts, "AlertBus", FakeAlertBus)
    story = Story(id="s1", title="Ethereum ETF approved", sources=[])
    ok = await nrt.publish_story_update(story)
    assert ok is True
    assert captured["subject"] == "news.story.updated"


@pytest.mark.asyncio
async def test_publish_story_update_fails_open(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Bus connect failure -> publish returns False, never raises."""

    class BoomBus:
        def __init__(self, subject: Any = None) -> None:
            pass

        async def connect(self) -> None:
            raise RuntimeError("no bus")

        async def publish_payload(self, payload: Any) -> bool:
            return False

        async def close(self) -> None:
            return None

    import rugbrain.alerts as alerts

    monkeypatch.setattr(alerts, "AlertBus", BoomBus)
    story = Story(id="s1", title="Ethereum ETF approved", sources=[])
    assert await nrt.publish_story_update(story) is False


# ── process_news_batch ────────────────────────────────────────────────────


def _article(article_id: str, title: str, url: str, published: str) -> dict[str, Any]:
    return {
        "id": article_id,
        "title": title,
        "url": url,
        "source": "coindesk.com",
        "summary": f"{title} — a test article summary with verifiable details.",
        "published_at": published,
    }


@pytest.mark.asyncio
async def test_process_news_batch_empty() -> None:
    assert await nrt.process_news_batch([]) == []


@pytest.mark.asyncio
async def test_process_news_batch_creates_story(monkeypatch: pytest.MonkeyPatch) -> Any:
    """New articles with no matching story create a fresh story."""
    articles = [
        _article(
            "a1", "Ethereum ETF approved by SEC", "https://coindesk.com/1", "2026-08-05T09:00:00Z"
        ),
        _article(
            "a2", "Ethereum ETF gets green light", "https://theblock.co/2", "2026-08-05T10:00:00Z"
        ),
    ]

    async def fake_find_matching(title: Any, embedding: Any, threshold: Any) -> None:
        return None

    async def fake_cluster_articles(
        articles: Any, threshold: float = 0.72
    ) -> Any:
        from rugbrain.newsflow.clustering import build_story

        return [build_story(articles)]

    async def fake_rank_story(story: Any) -> Any:
        story.composite_score = 88.0
        return story

    async def fake_store_story(story: Any) -> Any:
        return True

    async def fake_publish(story: Any) -> Any:
        return True

    import rugbrain.newsflow.ranking as rk
    import rugbrain.newsflow.realtime as mod

    monkeypatch.setattr(mod, "find_matching_story", fake_find_matching)
    monkeypatch.setattr(mod, "cluster_articles", fake_cluster_articles)
    monkeypatch.setattr(mod, "rank_story", fake_rank_story)
    monkeypatch.setattr(mod, "store_story", fake_store_story)
    monkeypatch.setattr(mod, "publish_story_update", fake_publish)
    monkeypatch.setattr(rk, "store_story", fake_store_story)

    # Embedding works (zero vector) so unmatched path is exercised.
    async def fake_get_embedding(text: Any) -> list[float]:
        return [1.0] * 4

    import rugbrain.embeddings as emb

    monkeypatch.setattr(emb, "get_embedding", fake_get_embedding)

    stories = await nrt.process_news_batch(articles)
    assert len(stories) == 1
    assert len(stories[0].sources) == 2


@pytest.mark.asyncio
async def test_process_news_batch_extends_existing(monkeypatch: pytest.MonkeyPatch) -> Any:
    """An article matching an existing story extends it (no new story)."""
    existing = Story(
        id="story-x",
        title="Ethereum ETF approved",
        summary="The SEC approved ether ETFs.",
        sources=[
            StorySource(
                article_id="s1",
                title="Ethereum ETF approved by SEC",
                url="https://coindesk.com/1",
                source="coindesk.com",
                summary="The SEC approved spot ether ETFs.",
            )
        ],
    )
    new_article = _article(
        "a2", "Ethereum ETF gets green light", "https://theblock.co/2", "2026-08-05T10:00:00Z"
    )

    async def fake_find_matching(
            title: Any, embedding: Any, threshold: Any
        ) -> Any:
        return existing

    async def fake_rank_story(story: Any) -> Any:
        story.composite_score = 90.0
        return story

    async def fake_store_story(story: Any) -> Any:
        return True

    async def fake_publish(story: Any) -> Any:
        return True

    import rugbrain.newsflow.realtime as mod

    monkeypatch.setattr(mod, "find_matching_story", fake_find_matching)
    monkeypatch.setattr(mod, "rank_story", fake_rank_story)
    monkeypatch.setattr(mod, "store_story", fake_store_story)
    monkeypatch.setattr(mod, "publish_story_update", fake_publish)

    async def fake_get_embedding(text: Any) -> list[float]:
        return [1.0] * 4

    import rugbrain.embeddings as emb

    monkeypatch.setattr(emb, "get_embedding", fake_get_embedding)

    stories = await nrt.process_news_batch([new_article])
    assert len(stories) == 1
    assert stories[0].id == "story-x"
    assert len(stories[0].sources) == 2  # merged, not duplicated


# ── merge helper ──────────────────────────────────────────────────────────


def test_merge_article_into_story_deduplicates_by_url() -> None:
    story = Story(
        id="story-x",
        title="Ethereum ETF approved",
        sources=[
            StorySource(
                article_id="s1",
                title="Ethereum ETF approved by SEC",
                url="https://coindesk.com/1",
                source="coindesk.com",
                summary="The SEC approved spot ether ETFs.",
            )
        ],
    )
    duplicate = _article(
        "s1-dup", "Ethereum ETF approved by SEC", "https://coindesk.com/1", "2026-08-05T09:00:00Z"
    )
    merged = nrt._merge_article_into_story(story, duplicate)
    assert len(merged.sources) == 1  # same URL -> skipped

    fresh = _article(
        "a2", "Ethereum ETF gets green light", "https://theblock.co/2", "2026-08-05T10:00:00Z"
    )
    merged2 = nrt._merge_article_into_story(story, fresh)
    assert len(merged2.sources) == 2
    assert merged2.id == "story-x"  # stable id preserved


# ── updater lifecycle ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_updater_start_stop() -> None:
    await nrt.start_news_story_updater()
    assert nrt.is_news_story_updater_running() is True
    await asyncio.sleep(0.05)
    stats = nrt.news_story_updater_stats()
    assert "runs" in stats
    await nrt.stop_news_story_updater()
    assert nrt.is_news_story_updater_running() is False
