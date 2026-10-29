"""Point builders for the news ingest pipeline — one chunk becomes one point.

Split out of ``news_ingest_pipeline`` (299 lines after the first extraction),
which was itself carved out of ``scripts/news_to_rag.py``'s 250-line ``run()``.
Nothing here decides *whether* a row is stored — that is the pipeline's job.
This module only turns a row plus its computed vectors into Qdrant payloads,
so the payload shape has exactly one definition.

Point ids are deterministic — ``uuid5("news:{news_id}:{idx}")`` — because the
first chunk's id IS the ``news_items.rag_embedding_id`` cursor marker. An id
scheme that is not reproducible makes re-runs duplicate points and leaves the
marker referencing nothing.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

log = logging.getLogger("news_ingest_points")

__all__ = [
    "CHUNK_OVERLAP",
    "CHUNK_SIZE",
    "article_text",
    "build_points",
    "chunk_point_id",
    "chunk_text",
    "derive_category",
    "iso_or_empty",
    "rate_payload",
]

#: Sliding-window size and overlap for the embed chunks (chars).
CHUNK_SIZE = 500
CHUNK_OVERLAP = 50
UUID_NS = uuid.NAMESPACE_DNS  # same namespace as rugbrain.qdrant_store._to_uuid


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Sliding-window chunker: ``size``-char windows with ``overlap`` overlap."""
    text = " ".join(text.split())
    if not text:
        return []
    if len(text) <= size:
        return [text]
    step = max(1, size - overlap)
    chunks: list[str] = []
    for i in range(0, len(text), step):
        chunk = text[i : i + size].strip()
        if len(chunk) >= overlap:  # drop tiny trailing slivers
            chunks.append(chunk)
    return chunks


def iso_or_empty(value: object) -> str:
    """ISO-8601 string for a datetime-like value, or ``""`` when absent."""
    iso = getattr(value, "isoformat", None)
    return iso() if iso else ""


def article_text(article: dict[str, Any]) -> str:
    """Title + summary + body — what is chunked and what the gate judges."""
    return "\n".join(
        filter(
            None,
            [
                article.get("title") or "",
                article.get("summary") or "",
                article.get("body_markdown") or "",
            ],
        )
    )


def derive_category(article: dict[str, Any]) -> str:
    """First chain mentioned, else ``crypto``."""
    chains = article.get("chains_mentioned") or []
    return str(chains[0]) if chains else "crypto"


def chunk_point_id(news_id: str, idx: int) -> str:
    """Deterministic point id: ``uuid5("news:{news_id}:{idx}")``."""
    return str(uuid.uuid5(UUID_NS, f"news:{news_id}:{idx}"))


def rate_payload(article: dict[str, Any], text: str) -> tuple[dict[str, Any], int]:
    """Multi-axis news rating; fail-open to a neutral 50 so ingest never breaks."""
    try:
        from rugbrain.news_rating import rate_article

        payload = rate_article(
            {
                "url": article.get("url") or "",
                "source": article.get("source") or "",
                "title": article.get("title") or "",
                "content": text,
                "published_at": article.get("published_at"),
                "corroborating_sources": 0,
                "chains_mentioned": article.get("chains_mentioned") or [],
                "tokens_mentioned": article.get("tokens_mentioned") or [],
            }
        ).to_payload()
        return payload, int(payload.get("quality_score", 50))
    except Exception as exc:  # rating must never block ingest
        log.warning("news_rating_failed news_id=%s err=%s", article.get("news_id"), exc)
        return {}, 50


def _normalized(article: dict[str, Any]) -> dict[str, Any]:
    """Article fields with the ``None`` cases resolved once, not per chunk."""
    chains = article.get("chains_mentioned") or []
    return {
        "title": article.get("title") or "",
        "source": article.get("source") or "",
        "url": article.get("url") or "",
        "published_at": iso_or_empty(article.get("published_at")),
        "category": derive_category(article),
        "sentiment": article.get("sentiment_score"),
        "chains": chains,
        "tokens": article.get("tokens_mentioned") or [],
        "chain": str(chains[0]) if chains else "",
    }


def _metadata(fields: dict[str, Any], part: dict[str, Any]) -> dict[str, Any]:
    """Payload metadata: the article's stable fields plus this run's identity."""
    return {
        "title": fields["title"],
        "source": fields["source"],
        "url": fields["url"],
        "published_at": fields["published_at"],
        "category": fields["category"],
        "sentiment": fields["sentiment"],
        "chains_mentioned": fields["chains"],
        "tokens_mentioned": fields["tokens"],
        "news_id": part["news_id"],
        "event_id": part["event_id"],
        "rating": part["rating"],
        "quality_score": part["quality"],
    }


def build_points(
    article: dict[str, Any],
    chunks: list[str],
    work: list[list[Any]],
    event_id: str,
    collection: str,
) -> list[dict[str, Any]]:
    """Qdrant points for one article, from the vectors already computed for it."""
    news_id = article["news_id"]
    fields = _normalized(article)
    rating, quality = rate_payload(article, article_text(article))
    part = {"news_id": news_id, "event_id": event_id, "rating": rating, "quality": quality}
    points: list[dict[str, Any]] = []
    for owner, idx, chunk, vec in work:
        if owner["news_id"] != news_id or vec is None:
            continue
        points.append(
            {
                "id": chunk_point_id(news_id, idx),
                "vector": vec,
                "payload": {
                    "content": chunk,
                    "metadata": _metadata(fields, part),
                    "source": fields["source"],
                    "severity": "info",
                    "chain": fields["chain"],
                    "collection": collection,
                },
            }
        )
        if len(points) >= len(chunks):
            break
    return points
