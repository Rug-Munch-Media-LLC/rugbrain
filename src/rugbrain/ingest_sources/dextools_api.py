"""DEXTools official API v2 — ingest source for the RAG.

WHY THIS EXISTS
    ``trending_fusion/sources.py`` carries a stub that says DEXTools is
    unavailable: *"promo feed needs a paid API key"*. We now hold a trial key
    (100k calls/month), so that claim is false and this source replaces it.

WHAT IT CONTRIBUTES THAT NOTHING ELSE DOES
    * **Inline scam audit.** Every row of the bulk token list carries
      honeypot / tax / mintable / blacklist / renounced state. That is a
      first-party risk signal we otherwise infer from several sources.
    * **DEXTools' own score.** ``dextScore`` (information, holders, pool,
      transactions, creation) is a second opinion beside our scanner.
    * **Real pool liquidity.** ``liquidityUsd`` plus reserves, inline on the pool
      list, for chains we cover.

CALL DISCIPLINE — the reason this source is shaped the way it is
    Measured 2026-11-12: the bulk endpoints return **50 items per call** and carry
    the useful fields INLINE. So one document is emitted per BATCH of 50, not per
    token. Emitting per token would cost 50x the calls for the same bytes, and
    100k/month does not survive a per-token design.

    Default run = 2 chains x 2 families x 1 call = 4 calls, ~200 rows. Both are
    arguments (``chains``, ``pages``), never constants, so a larger sweep is a
    deliberate choice.

LANE
    Corpus (4096-d Qwen3-Embedding-8B). This is market content, not memory.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from typing import Any

import httpx

from rugbrain.ingest_sources.base import IngestDoc, Source

log = logging.getLogger(__name__)

DEFAULT_COLLECTION = "market_data"
BASE = os.environ.get("DEXTOOLS_API_BASE", "https://public-api.dextools.io/trial")
KEY_FILE = os.environ.get("DEXTOOLS_API_KEY_FILE", "")
TIMEOUT = float(os.environ.get("DEXTOOLS_API_TIMEOUT_S", "20"))
#: Chains worth the budget by default. Each costs (pages x 2) calls per run.
DEFAULT_CHAINS = ("ether", "solana")
#: Pages per family per chain. 1 page = 50 rows = 1 call.
DEFAULT_PAGES = 1
PAGE_SIZE = 50
#: Gap between consecutive API calls, in seconds.
#:
#: MEASURED 2026-11-12: a 4-call run hit `HTTP 429 Too Many Requests` on the last
#: call. The trial plan is 100k/month but the per-second ceiling is much tighter
#: than the monthly one, so counting calls is not enough — they have to be spaced.
#: 1s is enough for the observed limit and costs 4s on a default run, which is
#: nothing against a 1800s timeout.
CALL_GAP_S = float(os.environ.get("DEXTOOLS_CALL_GAP_S", "1.0"))


def _key() -> str:
    """Key from the mounted file, then the environment. Never logged."""
    if KEY_FILE:
        try:
            with open(KEY_FILE, encoding="utf-8") as fh:
                value = fh.read().strip()
                if value:
                    return value
        except OSError:
            pass
    return os.environ.get("DEXTOOLS_API_KEY", "").strip()


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _window(hours: int = 24) -> tuple[str, str]:
    """`(from, to)`. Both are mandatory: the API 400s on a missing bound."""
    from datetime import UTC, datetime, timedelta

    to = datetime.now(UTC)
    fmt = "%Y-%m-%dT%H:%M:%S.000Z"
    return (to - timedelta(hours=hours)).strftime(fmt), to.strftime(fmt)


def pool_batch_doc(chain: str, rows: list[dict[str, Any]], hours: int) -> IngestDoc | None:
    """One document per 50-pool batch — not per pool. Pure, unit-testable."""
    live = [r for r in rows if r.get("liquidityUsd") is not None]
    if not live:
        return None
    lines = [
        f"DEXTools new pools on {chain}, last {hours}h: {len(rows)} pools "
        f"({len(live)} with liquidity).",
    ]
    for r in live[:25]:
        main = (r.get("mainToken") or {}).get("symbol") or "?"
        side = (r.get("sideToken") or {}).get("symbol") or "?"
        liq = r.get("liquidityUsd")
        price = r.get("priceUsd")
        var = r.get("variation24h")
        score = (
            (r.get("dextScore") or {}).get("total")
            if isinstance(r.get("dextScore"), dict)
            else None
        )
        lines.append(
            f"{main}/{side} pool {r.get('address')} exchange "
            f"{(r.get('exchange') or {}).get('name', '?')} liquidity ${liq:,.0f}"
            + (f" price {price}" if price not in (None, 0) else "")
            + (f" 24h {var:.1f}%" if isinstance(var, (int, float)) else "")
            + (f" dextScore {score}" if score else "")
        )
    content = "\n".join(lines)
    return IngestDoc(
        content=content,
        doc_id=f"dextools:pools:{chain}:{_hash(content)}",
        metadata={
            "chain": chain,
            "kind": "new_pools",
            "hours": hours,
            "pool_count": len(rows),
            "with_liquidity": len(live),
            "addresses": [r.get("address") for r in live[:50]],
        },
        doc_type="dex_pools",
        source="dextools",
        title=f"DEXTools {chain} new pools ({len(rows)})",
        url="",
    )


def token_batch_doc(chain: str, rows: list[dict[str, Any]], hours: int) -> IngestDoc | None:
    """One document per 50-token batch, carrying the INLINE audit verdicts."""
    flagged = []
    for r in rows:
        a = r.get("audit") or {}
        if not isinstance(a, dict):
            continue
        bad = []
        if str(a.get("isHoneypot", "")).lower() == "yes":
            bad.append("honeypot")
        if str(a.get("isPotentiallyScam", "")).lower() in ("yes", "warning"):
            bad.append(f"scam:{a.get('isPotentiallyScam')}")
        if str(a.get("isBlacklisted", "")).lower() == "yes":
            bad.append("blacklisted")
        if str(a.get("isMintable", "")).lower() in ("yes", "warning"):
            bad.append(f"mintable:{a.get('isMintable')}")
        if bad:
            flagged.append((r, bad))
    if not rows:
        return None
    lines = [
        f"DEXTools new tokens on {chain}, last {hours}h: {len(rows)} tokens, "
        f"{len(flagged)} carry a risk flag in their audit.",
    ]
    for r, bad in flagged[:20]:
        lines.append(f"RISK {r.get('symbol') or '?'} {r.get('address')} — {', '.join(bad)}")
    for r in rows[:10]:
        a = r.get("audit") or {}
        lines.append(
            f"{r.get('symbol') or '?'} {r.get('address')} "
            f"honeypot={a.get('isHoneypot')} mintable={a.get('isMintable')} "
            f"blacklist={a.get('isBlacklisted')}"
        )
    content = "\n".join(lines)
    return IngestDoc(
        content=content,
        doc_id=f"dextools:tokens:{chain}:{_hash(content)}",
        metadata={
            "chain": chain,
            "kind": "new_tokens",
            "hours": hours,
            "token_count": len(rows),
            "flagged_count": len(flagged),
            "flagged_addresses": [r.get("address") for r, _ in flagged[:50]],
        },
        doc_type="token_audit",
        source="dextools",
        title=f"DEXTools {chain} new tokens ({len(rows)}, {len(flagged)} flagged)",
        url="",
    )


class DextoolsSource(Source):
    """DEXTools API v2 -> market_data docs, one per 50-row batch."""

    name = "dextools_api"
    doc_type = "dex_pools"
    default_collection = DEFAULT_COLLECTION
    description = "DEXTools API v2: new pools, new tokens with inline scam audit (market_data)"
    timeout = TIMEOUT

    async def _fetch(self, client: httpx.AsyncClient, limit: int | None) -> list[IngestDoc]:
        key = _key()
        if not key:
            log.warning("dextools_source_no_key: set DEXTOOLS_API_KEY_FILE")
            return []
        chains = (
            tuple(
                c.strip() for c in os.getenv("DEXTOOLS_INGEST_CHAINS", "").split(",") if c.strip()
            )
            or DEFAULT_CHAINS
        )
        pages = int(os.getenv("DEXTOOLS_INGEST_PAGES", str(DEFAULT_PAGES)))
        start, end = _window(24)
        headers = {"X-API-Key": key, "accept": "application/json"}
        docs: list[IngestDoc] = []
        for chain in chains:
            for family, path, builder in (
                ("pool_list", f"/v2/pool/{chain}", pool_batch_doc),
                ("token_list", f"/v2/token/{chain}", token_batch_doc),
            ):
                for page in range(1, pages + 1):
                    params = {
                        "sort": "creationTime",
                        "order": "desc",
                        "from": start,
                        "to": end,
                        "page": page,
                        "pageSize": PAGE_SIZE,
                    }
                    # Space the calls: the monthly quota is generous, the per-second
                    # ceiling is not. A 429 here would drop a whole chain silently.
                    await asyncio.sleep(CALL_GAP_S)
                    try:
                        resp = await client.get(
                            BASE + path, params=params, headers=headers, timeout=self.timeout
                        )
                        if resp.status_code != 200:
                            # A non-200 used to become `{}` silently, so a throttled
                            # chain looked identical to a chain with no new tokens.
                            # That is how a 429 drops half a run without a trace.
                            log.warning(
                                "dextools_http status=%s chain=%s family=%s body=%s",
                                resp.status_code,
                                chain,
                                family,
                                resp.text[:120],
                            )
                            payload = {}
                        else:
                            payload = resp.json()
                    except Exception as exc:
                        log.warning(
                            "dextools_fetch_failed chain=%s %s: %s", chain, family, str(exc)[:120]
                        )
                        continue
                    rows = ((payload.get("data") or {}).get("results")) or []
                    if not rows:
                        break
                    doc = builder(chain, rows, 24)
                    if doc is not None:
                        docs.append(doc)
        if not docs:
            log.warning("dextools_produced_no_docs")
        return docs


__all__ = ["DextoolsSource", "pool_batch_doc", "token_batch_doc"]
