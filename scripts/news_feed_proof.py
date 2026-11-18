#!/usr/bin/env python3
"""Post-fix proof: the same feed query, before and after the gate/event collapse.

Reproduces what ``rugbrain_news`` does — one dense query across the three
served collections, ``per_source = limit // sources + 1``, min similarity 0.3 —
and reports the SAME result set through:

* ``raw``   — what the collections return (the pre-fix behaviour),
* ``gated`` — with the content gate only,
* ``final`` — with the gate + exact dedupe + event collapse (the new path).

Read-only: one embed call, three Qdrant queries, no writes.

    python3 scripts/news_feed_proof.py --limit 50
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import urllib.request
from typing import Any

from rugbrain.news_content_gate import assess_content
from rugbrain.news_qdrant_read import post, vector_name
from rugbrain.newsflow.feed_query import SOURCE_COLLECTIONS, select_feed_rows

QDRANT = os.getenv("QDRANT_URL", "http://127.0.0.1:6334")
EMBED = os.getenv("EMBEDDER_URL", "http://127.0.0.1:8004/v1").rstrip("/")
MODEL = os.getenv("RAG_EMBED_MODEL", "qwen3-embedding-8b")
QUERY = "crypto market intelligence"


def post_json(url: str, body: dict[str, Any]) -> dict[str, Any]:
    """POST to the embed lane (not Qdrant, so it keeps its own helper)."""
    req = urllib.request.Request(  # noqa: S310 — loopback URL from env
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=180) as resp:  # noqa: S310 — loopback
        return json.load(resp)


def embed(text: str) -> list[float]:
    result = post_json(f"{EMBED}/embeddings", {"model": MODEL, "input": [text]})
    return result["data"][0]["embedding"]


def search(collection: str, vector: list[float], limit: int) -> list[dict[str, Any]]:
    body: dict[str, Any] = {
        "query": vector,
        "limit": limit,
        "with_payload": True,
        "score_threshold": 0.3,
    }
    name = vector_name(collection)
    if name:
        body["using"] = name
    try:
        result = post(f"/collections/{collection}/points/query", body)["result"]
    except urllib.error.HTTPError:  # older Qdrant: /points/search
        legacy = {"vector": {"name": name, "vector": vector} if name else vector, **body}
        legacy.pop("query", None)
        legacy.pop("using", None)
        result = post(f"/collections/{collection}/points/search", legacy)["result"]
    points = result.get("points", result if isinstance(result, list) else [])
    rows = []
    for point in points:
        payload = point.get("payload") or {}
        meta = payload.get("metadata") or {}
        rows.append(
            {
                "content": payload.get("content") or "",
                "metadata": {**meta, "_source": collection, "_score": point.get("score")},
                "score": point.get("score"),
            }
        )
    return rows


def text_of(row: dict[str, Any]) -> str:
    """The same view the gate judges at ingest: title + lede + content.

    Not ``news_qdrant_read.doc_text`` — that reads a raw Qdrant point, and
    these rows are already flattened into the feed shape.
    """
    meta = row.get("metadata") or {}
    parts = [meta.get("title"), meta.get("summary"), meta.get("description")]
    parts.append(row.get("content"))
    return " ".join(str(p) for p in parts if p)


#: The gate that shipped BEFORE this change (result_quality, 2026-10-27).
#: Kept here only to measure what the fix changes; not used by the feed.
LEGACY_CHROME_MARKERS = (
    "visibility: hidden",
    "w-mod-js",
    "document.documentElement",
    "@context",
    "__NEXT_DATA__",
    "cookie-consent",
    "cookieconsent",
    "window.dataLayer",
    "<html",
    "<script",
    "<style",
)


def legacy_publishable(row: dict[str, Any]) -> bool:
    """Pre-fix gate, replicated so the report can state the delta."""
    content = str(row.get("content") or "").strip()
    if len(content) < 200:
        return False
    lowered = content.lower()
    if any(m.lower() in lowered for m in LEGACY_CHROME_MARKERS):
        return False
    alnum = sum(1 for ch in lowered if ch.isalnum() or ch.isspace())
    return alnum / len(lowered) >= 0.6


def composition(rows: list[dict[str, Any]]) -> dict[str, Any]:
    titles = [(r.get("metadata") or {}).get("title") or "" for r in rows]
    dup_titles = {
        t: n
        for t, n in collections.Counter(t.strip().lower() for t in titles if t).items()
        if n > 1
    }
    return {
        "rows": len(rows),
        "chrome": sum(1 for r in rows if not assess_content(text_of(r)).ok),
        "duplicate_titles": len(dup_titles),
        "duplicate_title_examples": dict(list(dup_titles.items())[:3]),
        "by_collection": dict(collections.Counter(r["metadata"]["_source"] for r in rows)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="feed query before/after proof")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--sources", default=",".join(SOURCE_COLLECTIONS))
    args = parser.parse_args()

    sources = [s.strip() for s in args.sources.split(",") if s.strip()]
    per_source = max(1, args.limit // max(1, len(sources)) + 1)
    vector = embed(QUERY)
    raw: list[dict[str, Any]] = []
    for key in sources:
        raw.extend(search(SOURCE_COLLECTIONS[key], vector, per_source))

    legacy = [r for r in raw if legacy_publishable(r)]
    gated = [r for r in raw if assess_content(text_of(r)).ok]
    final = select_feed_rows(raw, None, None, args.limit)

    print(
        json.dumps(
            {
                "query": QUERY,
                "limit": args.limit,
                "per_source": per_source,
                "raw": composition(raw),
                "legacy_gate": composition(legacy),
                "gated": composition(gated),
                "final": composition(final),
                "events_with_many_sources": [
                    {
                        "title": (r.get("metadata") or {}).get("title", "")[:90],
                        "event_id": r.get("event_id"),
                        "copy_count": r.get("copy_count"),
                        "sources": r.get("sources"),
                    }
                    for r in final
                    if (r.get("copy_count") or 1) > 1
                ][:10],
                "titles": [(r.get("metadata") or {}).get("title", "")[:90] for r in final],
            },
            indent=2,
        )
    )
    return None


if __name__ == "__main__":
    sys.exit(main())
