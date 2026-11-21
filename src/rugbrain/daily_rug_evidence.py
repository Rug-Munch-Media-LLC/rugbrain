"""SPDX-License-Identifier: MIT
Copyright (c) 2026 Rug Munch Media LLC

Evidence collection and sufficiency for the Daily Rug brief.

RAG first, always: every paragraph of a Daily Rug brief must trace to a
retrieved document with a URL. Two properties are enforced here, before a
single sentence is written:

*   **Every evidence row has a URL.** A hit without one cannot be cited, so it
    is dropped rather than paraphrased into an unsourced claim.
*   **Two independent sources, two publishers.** One wire story syndicated
    across ten domains is one source. Sufficiency counts distinct domains.

An evidence shortfall is a first-class result, not an exception: the caller
returns ``insufficient_evidence`` with this module's reason string attached.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any
from urllib.parse import urlparse

#: Families that may carry story evidence. Reference corpora are excluded:
#: they are undated and would let a 2019 incident into a 2026 brief.
EVIDENCE_COLLECTIONS: tuple[str, ...] = (
    "news_v2",
    "research_v2",
    "news_articles",
    "social_intel",
)

#: Collections whose payloads carry the `story` block (and therefore citations).
#: The search engine normally resolves names to their `_8b` twin, but the twins
#: are flat; evidence must read the rich originals. See `_default_search`.
_CITABLE_COLLECTIONS: frozenset[str] = frozenset(
    {"news_v2", "research_v2", "news_articles", "social_intel"}
)

#: Retrieval floor. Deliberately low — the cross-encoder does the triage.
DEFAULT_MIN_SIMILARITY = 0.3

#: Characters of a hit kept as its supporting snippet.
SNIPPET_CHARS = 420

#: (query, collections=, limit=, min_similarity=) -> hits.
SearchFn = Callable[..., Awaitable[Sequence[dict[str, Any]]]]


def _snippet(text: str) -> str:
    flat = " ".join(text.split())
    if len(flat) <= SNIPPET_CHARS:
        return flat
    cut = flat[:SNIPPET_CHARS].rsplit(". ", 1)[0]
    return (cut or flat[:SNIPPET_CHARS]).rstrip(" .,") + "."


def _publisher(url: str, metadata: dict[str, Any]) -> str:
    named = str(metadata.get("publisher") or metadata.get("source") or "").strip()
    if named:
        return named
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _is_url(value: Any) -> bool:
    """True when *value* is a usable absolute http(s) URL."""
    return isinstance(value, str) and value.startswith(("http://", "https://"))


def _listed_urls(sources: Any) -> list[str]:
    """Every ``url`` in a `story.sources` list, in the order given."""
    if not isinstance(sources, list):
        return []
    out: list[str] = []
    for src in sources:
        if not isinstance(src, dict):
            continue
        url = src.get("url")
        if _is_url(url):
            out.append(str(url).strip())
    return out


def _primary_url_from(sources: Any, primary_id: Any) -> str:
    """The URL of the source whose ``article_id`` is *primary_id*, or ``""``."""
    if not isinstance(sources, list) or not primary_id:
        return ""
    for src in sources:
        if isinstance(src, dict) and src.get("article_id") == primary_id:
            url = src.get("url")
            if _is_url(url):
                return str(url).strip()
    return ""


def _story_urls(story: Any) -> list[str]:
    """Every citable URL in a news_v2 `story` block, primary source first."""
    if not isinstance(story, dict):
        return []
    listed = _listed_urls(story.get("sources"))
    primary = _primary_url_from(story.get("sources"), story.get("primary_source_id"))
    if primary:
        return [primary, *[u for u in listed if u != primary]]
    return listed


def _primary_url(hit: dict[str, Any], metadata: dict[str, Any]) -> str:
    """The citable URL for a hit, across the collection families.

    ``news_v2`` nests its citations one level down in ``story.sources[].url``
    (the articles that were corroborated), so a top-level ``url`` lookup finds
    nothing and every story is rejected as uncitable. Prefer the story's primary
    source, then any listed source, then the flat fields.
    """
    direct = str(
        metadata.get("url") or metadata.get("source_url") or hit.get("url") or ""
    ).strip()
    if _is_url(direct):
        return direct
    urls = _story_urls(metadata.get("story"))
    return urls[0] if urls else ""


def _body_of(hit: dict[str, Any], metadata: dict[str, Any]) -> str:
    """The citable body text from whichever family supplied the hit."""
    return str(
        hit.get("content") or metadata.get("text") or metadata.get("title") or ""
    )


def _date_of(metadata: dict[str, Any]) -> str:
    """Publication date, truncated to a stable length."""
    return str(metadata.get("published") or metadata.get("ts") or "")[:32]


def normalise_hit(hit: dict[str, Any], index: int) -> dict[str, Any] | None:
    """Flatten one search hit, or return None when it cannot be cited."""
    metadata = hit.get("metadata") or {}
    url = _primary_url(hit, metadata)
    if not url:
        return None
    body = _body_of(hit, metadata)
    if not body.strip():
        return None
    title = str(metadata.get("title") or body.split("\n", 1)[0]).strip()[:140]
    return {
        "id": index,
        "title": title or url,
        "snippet": _snippet(body),
        "url": url,
        "publisher": _publisher(url, metadata),
        "date": _date_of(metadata),
        "collection": str(hit.get("collection") or ""),
        "score": float(hit.get("score") or hit.get("similarity") or 0.0),
    }


async def _default_search(
    query: str,
    *,
    collections: Sequence[str],
    limit: int,
    min_similarity: float,
) -> Sequence[dict[str, Any]]:
    """Vector search that keeps the CITABLE collection, not the `_8b` twin.

    WHY (2026-11-21): the search engine resolves every collection to its `_8b`
    twin (the lane the serving embedder populates). That is right for relevance
    search, but the `_8b` twins are FLAT — they carry `content` and `source` but
    not the `story` block that holds ``sources[].url``. A brief built from them
    has no citations to link, so every hit was rejected as uncitable and evidence
    collection returned zero.

    Evidence needs the rich collection. Query the named collection directly
    through the same embedder, and fall back to the shared path only if that
    yields nothing.
    """
    rich = [c for c in collections if c in _CITABLE_COLLECTIONS]
    if rich:
        try:
            from rugbrain.query_embedder import get_embedder

            embedder = await get_embedder()
            out: list[dict[str, Any]] = []
            for coll in rich:
                out.extend(
                    await embedder.search(query, coll, limit=limit, min_similarity=min_similarity)
                )
            if out:
                return out
        except (ImportError, RuntimeError, OSError, ValueError):
            pass

    from rugbrain.search.engine import search_multi_collection

    return await search_multi_collection(
        query=query,
        collections=list(collections),
        limit=limit,
        min_similarity=min_similarity,
    )


async def collect_evidence(
    topic: str,
    *,
    search_fn: SearchFn | None = None,
    collections: Sequence[str] = EVIDENCE_COLLECTIONS,
    limit: int = 10,
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
) -> list[dict[str, Any]]:
    """Retrieve citable evidence for ``topic``, de-duplicated by URL."""
    search = search_fn or _default_search
    hits = await search(topic, collections=collections, limit=limit, min_similarity=min_similarity)
    evidence: list[dict[str, Any]] = []
    seen: set[str] = set()
    for hit in hits:
        row = normalise_hit(hit, len(evidence) + 1)
        if row is None or row["url"] in seen:
            continue
        seen.add(row["url"])
        evidence.append(row)
    return evidence


def _publisher_key(url: str) -> str:
    """The independence key for one source URL.

    ``t.me/<channel>`` is a publisher per CHANNEL, not one publisher for all of
    Telegram: two different news channels are two independent sources. Every
    other host keeps the netloc rule.
    """
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if host in {"t.me", "telegram.me"}:
        channel = parsed.path.strip("/").split("/")[0]
        return f"t.me/{channel}" if channel else host
    return host


def sufficiency(evidence: Sequence[dict[str, Any]], min_sources: int = 2) -> tuple[bool, str]:
    """Two independent publishers or no brief.

    Returns ``(ok, reason)``; the reason always names the count that failed so
    the operator can tell a thin corpus from a thin query.
    """
    if len(evidence) < min_sources:
        return False, (f"only {len(evidence)} citable source(s) with a URL; need {min_sources}")
    domains = {_publisher_key(row.get("url") or "") for row in evidence if row.get("url")}
    if len(domains) < min_sources:
        listed = ", ".join(sorted(domains)) or "none"
        return False, (
            f"{len(evidence)} source(s) but {len(domains)} independent publisher(s) "
            f"({listed}); need {min_sources}"
        )
    return True, f"{len(evidence)} sources from {len(domains)} publishers"
