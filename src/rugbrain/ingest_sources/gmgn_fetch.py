"""GMGN HTTP calls for the ingest source — transport, kept out of the Source class.

Split out of ``gmgn.py``: that module carried both the fetch transport and the
doc rendering, and the structure gate caps a source at 260 lines. The split is
also the honest seam — this file talks to a provider and knows nothing about
``IngestDoc``; ``gmgn.py`` renders and knows nothing about HTTP.

Fail-open, per ``base.py``: every call returns ``[]`` (or ``None`` payload) and
logs on failure, so a flaky provider never aborts a batch.
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx

log = logging.getLogger(__name__)

BASE = "https://openapi.gmgn.ai"
UA = "RMI-RagBrain/0.1"
RANK_LIMIT = 50
CHAINS = ("sol",)
#: Rank windows worth a durable snapshot. Each costs one provider request.
WINDOWS = ("1h", "24h")


def auth_query() -> dict[str, Any]:
    """Per-request auth params: a second-resolution stamp and a replay nonce.

    Both are generated per call and never cached — the provider validates the
    stamp in a narrow window and rejects a reused nonce.
    """
    return {
        "timestamp": int(datetime.now(UTC).timestamp()),
        "client_id": str(uuid.uuid4()),
    }


def unwrap(body: Any) -> Any:
    """Take the innermost payload of a nested `{code, data:{code, data}}` body."""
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


def headers(key: str) -> dict[str, str]:
    return {"X-APIKEY": key, "User-Agent": UA}


async def rank_rows(
    client: httpx.AsyncClient, key: str, chain: str, window: str, deadline: float
) -> list[dict[str, Any]]:
    """Trending rows for one chain+window; `[]` on any failure."""
    query = {
        "chain": chain,
        "interval": window,
        "orderby": "swaps",
        "direction": "desc",
        "limit": RANK_LIMIT,
        **auth_query(),
    }
    try:
        resp = await client.get(
            BASE + "/v1/market/rank",
            params=query,
            headers=headers(key),
            timeout=deadline,
        )
        payload = unwrap(resp.json()) if resp.status_code == 200 else None
    except Exception as exc:
        log.warning("gmgn rank failed chain=%s window=%s err=%s", chain, window, str(exc)[:120])
        return []
    if not isinstance(payload, dict):
        return []
    rows = payload.get("rank")
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


async def creator_payload(client: httpx.AsyncClient, key: str, wallet: str, deadline: float) -> Any:
    """Launch history for one creator wallet, or None.

    Only wallets named in ``GMGN_WATCH_WALLETS`` are fetched. The list is
    opt-in because the provider quota is small: sweeping every creator a scan
    sees would exhaust it for the whole fleet.
    """
    query = {"chain": "sol", "wallet_address": wallet, "limit": 5, **auth_query()}
    try:
        resp = await client.get(
            BASE + "/v1/user/created_tokens",
            params=query,
            headers=headers(key),
            timeout=deadline,
        )
        return unwrap(resp.json()) if resp.status_code == 200 else None
    except Exception as exc:
        log.warning("gmgn creator failed wallet=%s err=%s", wallet[:8], str(exc)[:120])
        return None


def watched_wallets(limit: int = 3) -> list[str]:
    """Creator wallets to poll, from configuration. Never hardcoded."""
    raw = os.getenv("GMGN_WATCH_WALLETS", "")
    return [w.strip() for w in raw.split(",") if w.strip()][:limit]


__all__ = [
    "CHAINS",
    "RANK_LIMIT",
    "WINDOWS",
    "auth_query",
    "creator_payload",
    "headers",
    "rank_rows",
    "unwrap",
    "watched_wallets",
]
