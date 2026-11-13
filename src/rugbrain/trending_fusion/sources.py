"""Live adapters for trending fusion. DexScreener is wired; GMGN, DexTools and
the in-house scanner are NOT yet - they are reported as missing, never as zero.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

from rugbrain.trending_fusion import rows as rows_mod
from rugbrain.trending_fusion.chains import require_chain
from rugbrain.trending_fusion.discovery import gather_rows, sources_for
from rugbrain.trending_fusion.fuse import fuse, load_weights
from rugbrain.trending_fusion.rows import CANDIDATE_CAP

SEARCH_URL = "https://api.dexscreener.com/latest/dex/search?q={q}"
BOOSTS_URL = "https://api.dexscreener.com/token-boosts/top/v1"
PROFILES_URL = "https://api.dexscreener.com/token-profiles/latest/v1"
TOKENS_URL = "https://api.dexscreener.com/latest/dex/tokens/{addrs}"
UNWIRED = {
    "gmgn": "no stable public endpoint wired - holder_growth/bonding_progress unavailable",
    "scanner": "in-house scanner not called on this path - scanner_score unavailable",
    "social": "RAG social corpus not queried here - social_mentions unavailable",
}


async def _get_json(url: str) -> Any:
    import httpx

    async with httpx.AsyncClient(
        timeout=20.0, headers={"User-Agent": "rugbrain-trending/1.0"}
    ) as client:
        response = await client.get(url)
        response.raise_for_status()
        return response.json()


def _now_ms() -> float:  # re-exported for callers that predate rows.now_ms
    """Wall clock in milliseconds (pair timestamps are ms)."""
    return time.time() * 1000.0


async def trending_fused(
    chain: str = "solana",
    limit: int = 10,
    query: str | None = None,
    scanner_scores: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Fetch what is wired, fuse, and name every source that is not.

    Discovery = DexScreener latest token profiles + paid boosts (cap 30), then
    hydrated through /latest/dex/tokens for real volume/liquidity. GMGN and
    DexTools discovery are not wired, so this is a DexScreener sample, not the
    whole Solana market - stated in ``missing_sources``.
    """
    spec = require_chain(chain)
    chain = spec.name
    missing = dict(UNWIRED)
    if not spec.verified:
        missing["chain_unverified"] = (
            f"{spec.name}: discovery_source.verified_at={spec.verified_at!r} - unverified, "
            "ranked rows from this chain are not live-verified"
        )
    if spec.gap:
        missing["chain_gap"] = f"{spec.name}: {spec.gap}"
    profiles: Any = []
    boosts: Any = []
    try:
        profiles = await _get_json(PROFILES_URL)
    except Exception as exc:
        missing["dexscreener_profiles"] = f"profile fetch failed: {type(exc).__name__}"
    try:
        boosts = await _get_json(BOOSTS_URL)
    except Exception as exc:
        missing["dexscreener_boosts"] = f"boost fetch failed: {type(exc).__name__}"
    addresses = rows_mod.candidate_addresses(profiles, boosts, chain)
    pairs: list[dict[str, Any]] = []
    for start in range(0, len(addresses), CANDIDATE_CAP):
        chunk = addresses[start : start + CANDIDATE_CAP]
        try:
            payload = await _get_json(TOKENS_URL.format(addrs=",".join(chunk)))
            pairs.extend(payload.get("pairs") or [])
        except Exception as exc:
            missing["dexscreener_pairs"] = f"hydrate failed: {type(exc).__name__}"
    rows = rows_mod.pair_rows(pairs, chain) + rows_mod.boost_rows(boosts, chain)
    if scanner_scores:
        missing.pop("scanner", None)
        for address, risk in scanner_scores.items():
            rows.append(
                {
                    "source": "scanner",
                    "chain": chain,
                    "token_address": address,
                    "signals": {"risk_penalty": max(0.0, min(100.0, float(risk)) / 100.0)},
                }
            )
    extra = await gather_rows(chain, sources_for(chain))
    rows.extend(extra["rows"])
    missing.update(extra["missing"])
    missing["discovery_scope"] = (
        f"dexscreener {len(addresses)} addresses from latest profiles + boosts; {extra['scope']}"
    )
    result = fuse(rows, weights=load_weights(), limit=limit, missing_sources=missing)
    result["chain"] = chain
    result["verified"] = spec.verified
    result["gap"] = spec.gap
    return result
