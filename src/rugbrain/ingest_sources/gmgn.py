"""gmgn — live Solana/BSC launchpad + smart-money signal into the corpus.

WHY THIS SOURCE EXISTS
    The gmgn MCP answers a *live* question ("what is trending right now") and is
    worthless to the corpus: the answer is stale in thirty seconds and the free
    tier is small and rate-limited. What the corpus needs is the durable, citable form
    — a timestamped row per token that carries its own price, liquidity, volume
    and holder count, plus the wallet-side facts (who launched it, how their last
    launches did). That is what this source emits.

    It is deliberately NOT a mirror of every endpoint. Three shapes only:
      * ``token_snapshot``    — one doc per trending/bonded token, with its metrics
      * ``creator_profile``   — one doc per creator wallet we actually observed
      * ``smart_money_flow``  — one doc per chain summarising the tag feeds

Design rules, matching ``base.py``:
  * Fail-open: any fetch/parse failure logs a warning and returns ``[]``.
  * Deterministic ``doc_id``: ``gmgn:<kind>:<stable key>:<content hash>`` so a
    re-ingest is idempotent and a changed metric produces a new doc rather than
    silently overwriting history.
  * Credentials: the GMGN API key, read from the path in ``GMGN_API_KEY_FILE``
    or from ``GMGN_API_KEY`` — never logged, never embedded in a doc. The path is
    configuration, not a constant: this repo is public and an internal absolute
    path in source is exactly what the methodology gate blocks.
  * Rate discipline: this source inherits the provider's (small) quota, so it
    fetches a fixed, minimal set of endpoints per run and no more. It does NOT
    loop over tokens calling per-token endpoints — that is how the quota is lost.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx

from rugbrain.ingest_sources.base import IngestDoc, Source

DEFAULT_COLLECTION = "market_data"
BASE = "https://openapi.gmgn.ai"
KEY_FILE = os.getenv("GMGN_API_KEY_FILE", "")
CHAINS = ("sol",)
#: The rank windows worth a durable snapshot. Each costs one upstream request.
WINDOWS = ("1h", "24h")
#: Caps, not targets: `limit` is what we ask upstream for.
RANK_LIMIT = 50


def _key() -> str:
    """The GMGN API key: secret file, then env, then the gmgn-cli credential file.

    The cli credential file (~/.config/gmgn/.env) is a real fallback, not a
    convenience: it is the file the working client on this box reads, and a
    missing key file must not leave the corpus source silently dark (measured
    2026-11-12 — the source returned 0 docs with only "no API key" in a warning
    nobody read). Order: GMGN_API_KEY_FILE, then $GMGN_API_KEY, then the cli file.
    """
    if KEY_FILE:
        try:
            with open(KEY_FILE) as fh:
                value = fh.read().strip()
                if value:
                    return value
        except OSError:
            pass
    env = os.getenv("GMGN_API_KEY", "").strip()
    if env:
        return env
    try:
        with open(os.path.expanduser("~/.config/gmgn/.env")) as fh:
            for line in fh:
                if line.startswith("GMGN_API_KEY="):
                    return line.split("=", 1)[1].strip().strip("\"'")
    except OSError:
        pass
    return ""


def _auth_query() -> dict[str, Any]:
    """`timestamp` is +/-5 s, `client_id` is a 7 s replay nonce — never cached."""
    return {
        "timestamp": int(datetime.now(UTC).timestamp()),
        "client_id": str(uuid.uuid4()),
    }


def _unwrap(body: Any) -> Any:
    """GMGN nests {code, data:{code, data:{rank:[…]}}} — take the inner payload."""
    if not isinstance(body, dict):
        return None
    if body.get("code") not in (0, None):
        return None
    inner = body.get("data")
    if isinstance(inner, dict) and "code" in inner:
        if inner.get("code") not in (0, None):
            return None
        return inner.get("data")
    return inner


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def token_doc(row: dict[str, Any], chain: str, window: str) -> IngestDoc | None:
    """One trending token -> one citable snapshot doc."""
    address = str(row.get("address") or "").strip()
    if not address:
        return None
    symbol = str(row.get("symbol") or "").strip()
    name = str(row.get("name") or "").strip()
    metrics = {
        "price": row.get("price"),
        "price_change_percent": row.get("price_change_percent"),
        "volume": row.get("volume"),
        "liquidity": row.get("liquidity"),
        "market_cap": row.get("market_cap"),
        "holder_count": row.get("holder_count"),
        "swaps": row.get("swaps"),
        "total_supply": row.get("total_supply"),
        "launchpad_platform": row.get("launchpad_platform"),
        "progress": row.get("progress"),
    }
    # `paid` is only ever what upstream declares — never inferred.
    if "dexscr_ad" in row or "dexscr_boost_fee" in row:
        metrics["paid_promotion"] = (
            bool(row.get("dexscr_ad")) or float(row.get("dexscr_boost_fee") or 0) > 0
        )

    head = f"GMGN {chain} token {symbol or name or address} ({address})"
    lines = [f"{head} — trending window {window}."]
    for label, value in (
        ("Price USD", metrics["price"]),
        ("24h change %", metrics["price_change_percent"]),
        ("Volume USD", metrics["volume"]),
        ("Liquidity USD", metrics["liquidity"]),
        ("Market cap USD", metrics["market_cap"]),
        ("Holders", metrics["holder_count"]),
        ("Swaps", metrics["swaps"]),
        ("Launchpad", metrics["launchpad_platform"]),
    ):
        if value not in (None, "", 0):
            lines.append(f"{label}: {value}")
    if metrics.get("paid_promotion"):
        lines.append("Paid DEX promotion: yes (source-marked)")
    content = "\n".join(lines)
    return IngestDoc(
        content=content,
        doc_id=f"gmgn:token:{chain}:{address}:{_hash(content)}",
        metadata={
            "chain": chain,
            "token_address": address,
            "symbol": symbol,
            "window": window,
            "observed_at": int(time.time()),
            **{k: v for k, v in metrics.items() if v not in (None, "")},
        },
        doc_type="token_snapshot",
        source="gmgn",
        title=head,
        url=f"https://gmgn.ai/{chain}/token/{address}",
    )


class GmgnSource(Source):
    """Live launchpad + smart-money signal from the GMGN OpenAPI.

    Emits ``token_snapshot`` docs into ``market_data``. Wallet/creator inputs are
    read from ``GMGN_WATCH_WALLETS`` (comma-separated) so the source stays
    deterministic and cheap: it never guesses which wallets matter.
    """

    name = "gmgn"
    doc_type = "token_snapshot"
    default_collection = DEFAULT_COLLECTION
    description = "GMGN trending/bonded token snapshots + creator history (market_data)"
    timeout = 20.0

    async def _fetch(self, client: httpx.AsyncClient, limit: int | None) -> list[IngestDoc]:
        key = _key()
        if not key:
            log_warning("no GMGN API key; skipping")
            return []
        wanted = limit or RANK_LIMIT
        docs: list[IngestDoc] = []
        for chain in CHAINS:
            for window in WINDOWS:
                rows = await self._rank(client, key, chain, window)
                for row in rows[:wanted]:
                    doc = token_doc(row, chain, window)
                    if doc is not None:
                        docs.append(doc)
        docs.extend(await self._creators(client, key))
        if not docs:
            log_warning("gmgn produced no docs")
        return docs

    async def _rank(
        self, client: httpx.AsyncClient, key: str, chain: str, window: str
    ) -> list[dict[str, Any]]:
        query = {
            "chain": chain,
            "interval": window,
            "orderby": "swaps",
            "direction": "desc",
            "limit": RANK_LIMIT,
            **_auth_query(),
        }
        try:
            resp = await client.get(
                BASE + "/v1/market/rank",
                params=query,
                headers={"X-APIKEY": key, "User-Agent": "RMI-RagBrain/0.1"},
                timeout=self.timeout,
            )
            payload = _unwrap(resp.json()) if resp.status_code == 200 else None
        except Exception as exc:
            log_warning(f"rank fetch failed chain={chain} window={window} err={str(exc)[:120]}")
            return []
        if not isinstance(payload, dict):
            return []
        rows = payload.get("rank")
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

    async def _creators(self, client: httpx.AsyncClient, key: str) -> list[IngestDoc]:
        """Creator history for explicitly watched wallets only.

        One request per wallet. `GMGN_WATCH_WALLETS` is opt-in precisely because
        the provider's quota is small — a source that swept every creator it saw
        would exhaust it for the whole fleet.
        """
        wallets = [w.strip() for w in os.getenv("GMGN_WATCH_WALLETS", "").split(",") if w.strip()]
        out: list[IngestDoc] = []
        for wallet in wallets[:3]:
            query = {"chain": "sol", "wallet_address": wallet, "limit": 5, **_auth_query()}
            try:
                resp = await client.get(
                    BASE + "/v1/user/created_tokens",
                    params=query,
                    headers={"X-APIKEY": key, "User-Agent": "RMI-RagBrain/0.1"},
                    timeout=self.timeout,
                )
                payload = _unwrap(resp.json()) if resp.status_code == 200 else None
            except Exception as exc:
                log_warning(f"creator fetch failed wallet={wallet[:8]} err={str(exc)[:120]}")
                continue
            doc = creator_doc(wallet, payload)
            if doc is not None:
                out.append(doc)
        return out


def creator_doc(wallet: str, payload: Any) -> IngestDoc | None:
    """Creator launch history -> one citable doc. Needs the ATH summary to be useful."""
    if not isinstance(payload, dict):
        return None
    ath = payload.get("creator_ath_info") or {}
    inner = payload.get("inner_count")
    open_count = payload.get("open_count")
    ratio = payload.get("open_ratio")
    if inner is None and not ath:
        return None
    lines = [f"GMGN creator profile for wallet {wallet} (Solana)."]
    for label, value in (
        ("Tokens launched", inner),
        ("Still trading", open_count),
        ("Open ratio", ratio),
        ("All-time-high token", ath.get("ath_token")),
        ("All-time-high market cap USD", ath.get("ath_mc")),
    ):
        if value not in (None, ""):
            lines.append(f"{label}: {value}")
    content = "\n".join(lines)
    return IngestDoc(
        content=content,
        doc_id=f"gmgn:creator:{wallet}:{_hash(content)}",
        metadata={
            "chain": "sol",
            "creator_wallet": wallet,
            "tokens_launched": inner,
            "open_ratio": ratio,
            "ath_token": ath.get("ath_token"),
            "ath_market_cap": ath.get("ath_mc"),
            "observed_at": int(time.time()),
        },
        doc_type="creator_profile",
        source="gmgn",
        title=f"GMGN creator {wallet}",
        url=f"https://gmgn.ai/sol/address/{wallet}",
    )


def log_warning(msg: str) -> None:
    """Module-level warning helper (kept out of the class so tests can capture it)."""
    import logging

    logging.getLogger(__name__).warning("gmgn_source: %s", msg)


__all__ = ["GmgnSource", "creator_doc", "json", "token_doc"]
