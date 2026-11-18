"""The news ingest pipeline: plan → work → embed → store.

Extracted from ``scripts/news_to_rag.py``, which was 690 lines and carried
this whole body inside one 250-line ``run()``. The stages below are the same
operations in the same order; the only new thing is that each stage is a
method, so a failure names what failed.

Order is load-bearing:

1. :meth:`Pipeline.plan` applies the content gate FIRST — chrome must never
   cost an embed call or a Qdrant point (measured 2026-10-29: 25 of 51 rows a
   generic query returned were scraped page chrome).
2. :meth:`Pipeline.work` flattens to ``(article, chunk_idx, chunk, vector)``.
   ``chunk_idx`` is the PER-ARTICLE index; a global index corrupts point ids
   and breaks the first-chunk cursor marker.
3. :meth:`Pipeline.embed` batches across articles, then
4. :meth:`Pipeline.store` resolves the event id, builds points and upserts.

```text
rows ─gate─► articles ─chunk─► work ─embed─► vectors ─identity─► points ─► Qdrant
```

The point/payload builders live in ``rugbrain.news_ingest_points`` so this
module stays about orchestration and order.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

from rugbrain.news_ingest_identity import EventResolver, gate_reason
from rugbrain.news_ingest_points import article_text, build_points, chunk_point_id, chunk_text
from rugbrain.newsflow.filter import is_noise_article

log = logging.getLogger("news_ingest_pipeline")

__all__ = ["CANDIDATE_SQL_HEAD", "Pipeline", "candidate_query", "load_candidates"]

#: Static SQL. Only the sort direction and the shard clause are interpolated,
#: and both come from fixed values, never from a request.
CANDIDATE_SQL_HEAD = (
    "SELECT news_id, url, title, summary, body_markdown, source, "  # nosec B608
    "published_at, chains_mentioned, tokens_mentioned, sentiment_score, "
    "category "  # load-bearing: is_noise_article() keeps topical rows on category alone
    "FROM news_items "
    "WHERE (rag_embedding_id IS NULL OR rag_embedding_id = news_id) "
    "AND NOT COALESCE(rag_excluded, false)"
)
_ORDER = {"asc": "ORDER BY published_at ASC", "desc": "ORDER BY published_at DESC"}


def candidate_query(newest_first: bool, shards: int) -> tuple[str, bool]:
    """(SQL, uses_shard_params) for the backlog pick."""
    shard_sql = " AND mod(abs(hashtext(news_id)), $2) = $3 " if shards > 1 else ""
    order = _ORDER["desc" if newest_first else "asc"]
    return f"{CANDIDATE_SQL_HEAD}{shard_sql}{order} LIMIT $1", shards > 1


async def load_candidates(
    conn: Any, limit: int, newest_first: bool, shard: int, shards: int
) -> list[Any]:
    """Rows never embedded, or carrying the old fake ``rag_embedding_id`` marker."""
    query, uses_shard = candidate_query(newest_first, shards)
    args: list[Any] = [limit]
    if uses_shard:
        args += [shards, shard % shards]
    return await conn.fetch(query, *args)


@dataclass
class Pipeline:
    """One ingest run's I/O handles and counters."""

    conn: Any
    client: Any
    base: str
    collection: str
    stats: dict[str, Any]
    resolver: EventResolver

    async def plan(
        self, rows: list[Any], max_chunks: int
    ) -> list[tuple[dict[str, Any], list[str]]]:
        """Gate every row, then chunk it within the run budget."""
        articles: list[tuple[dict[str, Any], list[str]]] = []
        total = 0
        for row in rows:
            article = dict(row)
            reason = gate_reason(
                article.get("title"), article.get("summary"), article.get("body_markdown")
            )
            if reason:
                await self._exclude(article["news_id"], reason)
                continue
            chunks = chunk_text(article_text(article))
            if not chunks:
                continue
            if total + len(chunks) > max_chunks:
                articles.append((article, chunks[: max(0, max_chunks - total)]))
                break
            articles.append((article, chunks))
            total += len(chunks)
        log.info("prechunked articles=%d chunks=%d budget=%d", len(articles), total, max_chunks)
        return articles

    async def _exclude(self, news_id: str, reason: str) -> None:
        """Mark the row excluded in Postgres so it is never retried."""
        key = "skipped_noise" if reason == "noise_filter" else "skipped_chrome"
        self.stats[key] = self.stats.get(key, 0) + 1
        await self.conn.execute(
            "UPDATE news_items SET rag_excluded=true, rag_exclusion_reason=$2 WHERE news_id=$1",
            news_id,
            reason[:120],
        )

    def work(self, articles: list[tuple[dict[str, Any], list[str]]]) -> list[list[Any]]:
        """Flat ``[article, chunk_idx, chunk, vector]`` rows for batch embedding."""
        return [
            [article, idx, chunk, None]
            for article, chunks in articles
            for idx, chunk in enumerate(chunks)
        ]

    async def embed(self, work: list[list[Any]], model: str, embed_fn: Any) -> None:
        """Fill the vector slot in place, counting a failed batch as errors."""
        batch_size = int(os.getenv("NEWS_TO_RAG_BATCH", "16"))
        for start in range(0, len(work), batch_size):
            batch = work[start : start + batch_size]
            vecs = await embed_fn(self.client, self.base, model, [item[2] for item in batch])
            if vecs is None:
                self.stats["errors"] += len(batch)
                continue
            for item, vec in zip(batch, vecs, strict=True):
                item[3] = vec

    async def store(
        self, articles: list[tuple[dict[str, Any], list[str]]], work: list[list[Any]], upsert: Any
    ) -> None:
        """Resolve identity and upsert article by article."""
        for article, chunks in articles:
            news_id = article["news_id"]
            event_id = self.resolver.resolve(
                news_id,
                article.get("title"),
                article.get("summary"),
                _first_vector(work, news_id),
            )
            self.stats["near_dup_hits"] = self.resolver.hits
            if is_noise_article(article):
                await self._exclude(news_id, "noise_filter")
                continue
            points = build_points(article, chunks, work, event_id, self.collection)
            if not points or not await upsert(self.client, self.base, points):
                self.stats["errors"] += 1
                continue
            await self.conn.execute(
                "UPDATE news_items SET rag_embedding_id=$1 WHERE news_id=$2",
                chunk_point_id(news_id, 0),
                news_id,
            )
            self.stats["articles_embedded"] += 1
            self.stats["chunks_embedded"] += len(points)
            self.stats["points_upserted"] += len(points)
            log.info("embedded news_id=%s chunks=%d", news_id, len(points))


def _first_vector(work: list[list[Any]], news_id: str) -> list[float] | None:
    """The article's first computed vector, or None when none succeeded."""
    return next(
        (item[3] for item in work if item[0]["news_id"] == news_id and item[3]),
        None,
    )
