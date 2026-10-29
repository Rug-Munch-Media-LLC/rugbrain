"""The two orderings the ingest split must not silently break.

1. **The content gate runs BEFORE embed.** A rejected row must never reach an
   embedding call — that is the whole point of the gate (chrome used to cost a
   Qdrant point and a lane request per run).
2. **Event inheritance.** A copy of a story that is already in the run gets the
   parent's ``event_id``; a different story gets its own.

Both are asserted against :class:`rugbrain.news_ingest_pipeline.Pipeline`, the
object that owns the order. Fakes are used only for the two transports
(Postgres execute, embedder, Qdrant upsert); every decision under test is real
code.
"""

from __future__ import annotations

from typing import Any

from rugbrain.news_event_id import event_id_for
from rugbrain.news_ingest_identity import EventResolver
from rugbrain.news_ingest_pipeline import Pipeline

GOOD_BODY = (
    "The regulator said the approval covers tokenized equities settled on a public "
    "blockchain, with trading expected to begin once the venue completes a thirty day "
    "supervised pilot. Market makers welcomed the decision and said liquidity would "
    "follow the listing."
)

CHROME_BODY = (
    "@font-face {font-family:'Archivo';src:url(/fonts/archivo.woff2) format('woff2');}"
    ".nav{visibility: hidden} .ticker{color:var(--muted)} section#section-mvtsfl{}"
)


def _row(news_id: str, title: str, body: str, category: str = "bitcoin") -> dict[str, Any]:
    return {
        "news_id": news_id,
        "url": f"https://example.test/{news_id}",
        "title": title,
        "summary": "",
        "body_markdown": body,
        "source": "example.test",
        "published_at": None,
        "chains_mentioned": [],
        "tokens_mentioned": [],
        "sentiment_score": 0.0,
        "category": category,
    }


def _stats() -> dict[str, Any]:
    return {
        "articles_scanned": 0,
        "articles_embedded": 0,
        "chunks_embedded": 0,
        "points_upserted": 0,
        "errors": 0,
    }


class _Conn:
    """Postgres stand-in: records every statement in run order."""

    def __init__(self, ops: list[tuple[Any, ...]]) -> None:
        self.ops = ops

    async def execute(self, sql: str, *args: Any) -> str:
        self.ops.append(("execute", sql, *args))
        return "UPDATE 1"

    async def fetch(self, *_a: Any, **_k: Any) -> list[Any]:  # pragma: no cover - unused
        return []


def _pipeline(stats: dict[str, Any], ops: list[tuple[Any, ...]]) -> Pipeline:
    return Pipeline(
        conn=_Conn(ops),
        client=None,
        base="http://qdrant.test",
        collection="news_v2_8b",
        stats=stats,
        resolver=EventResolver(),
    )


async def test_gate_runs_before_embed() -> None:
    """A rejected row never reaches an embedding call, and is marked in Postgres."""
    ops: list[tuple[Any, ...]] = []
    stats = _stats()
    pipeline = _pipeline(stats, ops)
    rows = [
        _row("chrome-1", "Latest headlines", CHROME_BODY),
        _row("good-1", "SEC Clears Tokenized Stocks To Trade Onchain", GOOD_BODY),
    ]

    articles = await pipeline.plan(rows, max_chunks=100)
    work = pipeline.work(articles)

    embedded: list[str] = []

    async def embed_fn(
        _client: Any, _base: str, _model: str, texts: list[str]
    ) -> list[list[float]]:
        ops.append(("embed", len(texts)))
        embedded.extend(texts)
        return [[0.5, 0.5, 0.5, 0.5] for _ in texts]

    await pipeline.embed(work, "qwen3-embedding-8b", embed_fn)

    # the gate rejected exactly one row, and nothing from it was embedded
    assert stats["skipped_chrome"] == 1
    assert len(embedded) == len(work) == len(articles[0][1])
    assert not any("@font-face" in text for text in embedded)
    # the rejection is recorded BEFORE the embed call — the ordering under test
    assert ops[0][0] == "execute" and "rag_excluded" in ops[0][1]
    assert ops[0][2] == "chrome-1"
    assert "chrome-1" not in [article["news_id"] for article, _ in articles]


async def test_copy_inherits_parent_event_id() -> None:
    """A near-identical copy gets the parent's event_id; a different story does not."""
    ops: list[tuple[Any, ...]] = []
    stats = _stats()
    pipeline = _pipeline(stats, ops)

    original = _row("news-a", "Coinbase Launches Fifteen Minute Crypto Markets", GOOD_BODY)
    copy = _row("news-b", "Coinbase Releases Hourly Bitcoin Price Markets", GOOD_BODY)
    other = _row("news-c", "Solana Validator Upgrade Clears Final Vote", GOOD_BODY)

    parent_event = event_id_for(original["title"], original["summary"])
    assert parent_event != event_id_for(copy["title"], copy["summary"])  # different headlines

    same = [0.1, 0.2, 0.3, 0.4]
    distinct = [0.9, -0.9, 0.0, 0.0]
    articles = [
        (original, ["chunk a"]),
        (copy, ["chunk b"]),
        (other, ["chunk c"]),
    ]
    work = [
        [original, 0, "chunk a", same],
        [copy, 0, "chunk b", list(same)],
        [other, 0, "chunk c", distinct],
    ]

    upserted: list[dict[str, Any]] = []

    async def upsert(_client: Any, _base: str, points: list[dict[str, Any]]) -> bool:
        upserted.extend(points)
        return True

    await pipeline.store(articles, work, upsert)

    by_id = {point["payload"]["metadata"]["news_id"]: point for point in upserted}
    assert set(by_id) == {"news-a", "news-b", "news-c"}
    assert by_id["news-a"]["payload"]["metadata"]["event_id"] == parent_event
    assert by_id["news-b"]["payload"]["metadata"]["event_id"] == parent_event
    assert by_id["news-c"]["payload"]["metadata"]["event_id"] != parent_event
    assert stats["articles_embedded"] == 3
