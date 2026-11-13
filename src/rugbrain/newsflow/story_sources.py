"""Story source extraction and timeline helpers.

Split out of :mod:`rugbrain.newsflow.clustering` (2026-10-25, size ratchet).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from rugbrain.newsflow.cluster_core import StorySource


def _parse_dt(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except ValueError:
        return None


def _tier_for(credibility: float) -> str:
    """Credibility band -> tier label.

    Named for the complexity gate: the inline ternary chain this replaces read as
    punctuation and counted as three branches inside an already-branchy loop.
    """
    if credibility >= 75:
        return "established"
    return "independent" if credibility >= 50 else "unknown"


def _one_source(article: dict[str, Any], derived: dict[str, Any]) -> StorySource:
    """The StorySource for one article, from values the caller already derived.

    Takes one record rather than eight positional parameters (the params gate): the
    derived values are a single fact about the article, not eight independent ones.
    """
    return StorySource(
        article_id=str(article.get("id") or ""),
        title=derived["title"],
        url=derived["url"],
        source=str(article.get("source") or ""),
        domain=derived["domain"],
        credibility=derived["credibility"],
        tier=_tier_for(derived["credibility"]),
        leaning=derived["leaning"],
        published_at=(
            article.get("published_at") if article.get("published_at") is not None else None
        ),
        summary=derived["summary"][:800],
        sentiment=derived["sentiment"],
    )


def _sources_from_articles(
    articles: list[dict[str, Any]],
    story_id: str,
) -> list[StorySource]:
    """Map raw article dicts to StorySource entries with credibility/leaning."""
    from rugbrain.news_rating import domain_from_url, source_reputation_score
    from rugbrain.newsflow.sources import EXTENDED_SOURCE_LEANINGS
    from rugbrain.sentiment_engine import analyze_text_sentiment

    sources: list[StorySource] = []
    for article in articles:
        url = str(article.get("url") or "")
        domain = domain_from_url(url)
        source_name = str(article.get("source") or "")
        title = str(article.get("title") or "").strip()
        summary = str(article.get("summary") or article.get("content") or "")[:2000]
        text = f"{title}. {summary}" if title else summary
        sources.append(
            _one_source(
                article,
                {
                    "domain": domain,
                    "leaning": EXTENDED_SOURCE_LEANINGS.get(domain, "unknown"),
                    "credibility": source_reputation_score(source_name, url),
                    "sentiment": analyze_text_sentiment(text).sentiment,
                    "title": title,
                    "summary": summary,
                    "url": url,
                },
            )
        )
    return sources


def _build_timeline(sources: list[StorySource]) -> list[dict[str, Any]]:
    """Chronological timeline of the story's sources."""
    timeline = [
        {
            "published_at": src.published_at,
            "title": src.title,
            "source": src.source,
            "url": src.url,
            "article_id": src.article_id,
        }
        for src in sources
    ]
    timeline.sort(
        key=lambda item: _parse_dt(item["published_at"]) or datetime.min.replace(tzinfo=UTC)
    )
    return timeline
