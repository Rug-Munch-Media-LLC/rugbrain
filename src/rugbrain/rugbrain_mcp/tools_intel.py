"""Investigation / intel tools for the rugbrain-mcp facade (split out of server.py)."""

from __future__ import annotations

import os
from typing import Any

from rugbrain.rugbrain_mcp.app import _call, mcp


@mcp.tool(name="rugbrain_analyze")
def rugbrain_analyze(address: str, chain: str = "ethereum") -> dict[str, Any]:
    """Full risk analysis for an address (3-pillar: scam/wallet/contract).

    Args:
        address: Token, contract, or wallet address.
        chain: Chain of the address (default: ethereum).
    """
    return _call("/api/v1/rag/v2/scam-check", {"address": address, "chain": chain})


@mcp.tool(name="rugbrain_scam_check")
def rugbrain_scam_check(
    address: str, chain: str = "ethereum", limit: int = 10, tier: str = "free"
) -> dict[str, Any]:
    """Scam-check an address (RugBrain 3-pillar verdict).

    Args:
        address: Token, contract, or wallet address.
        chain: Chain (default: ethereum).
        limit: Max matches (1-100, default 10).
        tier: free or pro (default: free).
    """
    return _call(
        "/api/v1/rag/v2/scam-check",
        {"address": address, "chain": chain, "limit": max(1, min(limit, 100)), "tier": tier},
    )


@mcp.tool(name="rugbrain_wallet_profile")
def rugbrain_wallet_profile(address: str, max_hops: int = 2) -> dict[str, Any]:
    """Entity investigation for an address: labels, risk verdict, related intel.

    Two layers, merged, because they answer different questions:

      * ``entity`` — the attribution registry (deployment-configured): is this a
        CEX, an OFAC entry, a KOL with a known handle, a token creator, a
        deployer. Exact-match, primary-key lookup — an address is an identifier,
        and ANN over identifiers returns a different wallet.
      * ``profile`` — the Qdrant label corpora (wallet_v2_8b,
        wallet_profiles_8b, known_scams_8b) for prose-level scam context.

    ``found=false`` on BOTH means the address is UNSEEN, not clean.

    Args:
        address: Wallet/contract address to investigate.
        max_hops: Max graph traversal depth (1-5, default 2). Recorded for
            compatibility; the label corpora are flat.
    """
    out = _call(
        "/api/v1/rag/investigate",
        body={"query": address, "type": "wallet", "max_hops": max(1, min(max_hops, 5))},
    )
    # The registry half, via the SAME service the HTTP route uses, so the two
    # surfaces cannot drift on payload shape or on the "unseen is not clean" rule.
    try:
        from rugbrain.entity_service import merge_into

        out = merge_into(out, address)
    except Exception:
        pass
    return out


# RETIRED 2026-10-27: rugbrain_alerts. GET /api/v1/alerts/recent reads a
# PER-PROCESS in-memory store (realtime_alerts._store) that only a detector
# loop inside the API process can fill; the MCP facade talks to a different
# process, so the tool returned {"count": 0, "alerts": []} on every call. Its
# one Qdrant-backed alternative, /api/v1/alerts/live, reads the live_threats
# collection, which holds 0 points. There was no signal to repair, so the tool
# was removed rather than left answering "no alerts" with confidence.


@mcp.tool(name="rugbrain_news")
def rugbrain_news(
    query: str = "",
    limit: int = 20,
    sources: str = "youtube,podcast,newsletter,news",
    category: str | None = None,
    min_date: str | None = None,
) -> dict[str, Any]:
    """Unified news feed across YouTube, podcasts, newsletters, and news.

    Args:
        query: Search query across all sources (default: empty = latest).
        limit: Max results (1-100, default 20).
        sources: Comma-separated sources (default: all).
        category: Filter by category (optional).
        min_date: ISO date filter YYYY-MM-DD (optional).
    """
    params: dict[str, Any] = {"q": query, "limit": max(1, min(limit, 100)), "sources": sources}
    if category:
        params["category"] = category
    if min_date:
        params["min_date"] = min_date
    return _call("/api/v1/feed/all", params)


@mcp.tool(name="rugbrain_sentiment")
def rugbrain_sentiment(
    address: str,
    chain: str = "ethereum",
    include_social: bool = True,
    include_news: bool = True,
) -> dict[str, Any]:
    """Aggregate sentiment for a token from RAG collections.

    Args:
        address: Token/contract address.
        chain: Chain (default: ethereum).
        include_social: Include social_intel collection (default true).
        include_news: Include news_articles collection (default true).
    """
    return _call(
        f"/api/v1/sentiment/token/{address}",
        {
            "chain": chain,
            "include_social": str(include_social).lower(),
            "include_news": str(include_news).lower(),
        },
    )


@mcp.tool(name="rugbrain_vector_landscape")
def rugbrain_vector_landscape() -> dict[str, Any]:
    """Live map of every vector space in the fleet: collections, dims, point counts, mismatch flags."""
    return _call("/api/v1/search/vector-landscape")


@mcp.tool(name="rugbrain_health")
def rugbrain_health(full: bool = False) -> dict[str, Any]:
    """RugBrain health endpoints.

    Args:
        full: If true, call /api/v1/health/full; otherwise /health and /ready.
    """
    if full:
        return _call("/api/v1/health/full")
    return _call("/health")


# ── Market-specialist surface (moved in 2026-10-12) ──────────────────


@mcp.tool(name="rugbrain_juicy")
def rugbrain_juicy(kind: str = "", limit: int = 20) -> dict[str, Any]:
    """Ranked exploit/hack/scam/zero-day/advisory/detection feed.

    The ranking is materialised nightly by ``scripts/rank_juicy_content.py``
    over the SHARED Qdrant (recency + severity + corroboration + relevance)
    and served from one small JSON file — never recomputed per request.

    Args:
        kind: exploit|hack|scam|advisory|detection ('' = all public kinds).
        limit: Max ranked items (1-200, default 20).

    ``kind=detection`` needs the operator's internal key (the server fails
    closed without ``RUGBRAIN_INTERNAL_CODE_KEY``); the detection playbooks
    are internal even though the incident collections are public.
    """
    return _call(
        "/api/v1/intel/ranking",
        {"kind": kind, "limit": max(1, min(limit, 200))},
        extra_headers={"x-internal-code-key": os.getenv("RUGBRAIN_INTERNAL_CODE_KEY", "")},
    )
