"""gmgn — live launchpad token + creator snapshots into the corpus.

A live MCP answers "what is trending now" and is worth nothing to a corpus: it
is stale in thirty seconds. This source emits the durable, citable form instead —
one timestamped doc per token carrying its price, liquidity, volume and holders,
plus one per observed creator wallet.

Shapes: ``token_snapshot`` (per token), ``creator_profile`` (per creator).

Contract, per ``base.py``:
  * Fail-open — any fetch/parse failure logs and returns ``[]``.
  * Idempotent — ``doc_id`` embeds a content hash, so a changed metric produces a
    new doc rather than overwriting history.
  * Credentials — key from ``GMGN_API_KEY_FILE`` or ``GMGN_API_KEY``; never
    logged, never in a doc. The path is configuration, not a constant.
  * Rate discipline — a fixed, minimal endpoint set per run. It never loops over
    tokens calling per-token endpoints; that is how the provider quota is lost.
"""

from __future__ import annotations

import hashlib
import os
import time
from typing import Any

import httpx

from rugbrain.ingest_sources import gmgn_fetch as fetch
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


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


#: Fields carried into metadata/doc, in render order. One table, so adding a
#: metric is a row here rather than another branch in the renderer.
_METRIC_LABELS: tuple[tuple[str, str], ...] = (
    ("price", "Price USD"),
    ("price_change_percent", "24h change %"),
    ("volume", "Volume USD"),
    ("liquidity", "Liquidity USD"),
    ("market_cap", "Market cap USD"),
    ("holder_count", "Holders"),
    ("swaps", "Swaps"),
    ("launchpad_platform", "Launchpad"),
)


def _paid_promotion(row: dict[str, Any]) -> bool | None:
    """True only when the source itself marks promotion; None when it says nothing.

    `None` and `False` are different claims: "upstream did not mark this" is not
    "we checked and it is unpaid".
    """
    if "dexscr_ad" not in row and "dexscr_boost_fee" not in row:
        return None
    try:
        fee = float(row.get("dexscr_boost_fee") or 0)
    except (TypeError, ValueError):
        fee = 0.0
    return bool(row.get("dexscr_ad")) or fee > 0


def _metrics(row: dict[str, Any]) -> dict[str, Any]:
    """The metric subset of a rank row, plus the paid flag when upstream declares it."""
    out = {key: row.get(key) for key, _ in _METRIC_LABELS}
    if "total_supply" in row:
        out["total_supply"] = row["total_supply"]
    paid = _paid_promotion(row)
    if paid is not None:
        out["paid_promotion"] = paid
    return out


def _render(head: str, window: str, metrics: dict[str, Any]) -> str:
    """The citable prose: one line per present metric, paid promotion last."""
    lines = [f"{head} — trending window {window}."]
    for key, label in _METRIC_LABELS:
        value = metrics.get(key)
        if value not in (None, "", 0):
            lines.append(f"{label}: {value}")
    if metrics.get("paid_promotion"):
        lines.append("Paid DEX promotion: yes (source-marked)")
    return "\n".join(lines)


def token_doc(row: dict[str, Any], chain: str, window: str) -> IngestDoc | None:
    """One trending token -> one citable snapshot doc."""
    address = str(row.get("address") or "").strip()
    if not address:
        return None
    symbol = str(row.get("symbol") or "").strip()
    name = str(row.get("name") or "").strip()
    metrics = _metrics(row)
    head = f"GMGN {chain} token {symbol or name or address} ({address})"
    content = _render(head, window, metrics)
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
    """Live launchpad token + creator snapshots. Transport lives in `gmgn_fetch`.

    Reads only: this source never writes the entity registry, and it never
    guesses a metric the provider did not return.
    """

    name = "gmgn"
    doc_type = "token_snapshot"
    default_collection = DEFAULT_COLLECTION
    description = "GMGN trending token snapshots + creator history (market_data)"
    timeout = 20.0

    async def _fetch(self, client: httpx.AsyncClient, limit: int | None) -> list[IngestDoc]:
        key = _key()
        if not key:
            log_warning("no GMGN API key; skipping")
            return []
        wanted = limit or fetch.RANK_LIMIT
        docs: list[IngestDoc] = []
        for chain in fetch.CHAINS:
            for window in fetch.WINDOWS:
                rows = await fetch.rank_rows(client, key, chain, window, self.timeout)
                docs.extend(
                    doc
                    for row in rows[:wanted]
                    if (doc := token_doc(row, chain, window)) is not None
                )
        for wallet in fetch.watched_wallets():
            payload = await fetch.creator_payload(client, key, wallet, self.timeout)
            doc = creator_doc(wallet, payload)
            if doc is not None:
                docs.append(doc)
        if not docs:
            log_warning("gmgn produced no docs")
        return docs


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


__all__ = ["GmgnSource", "creator_doc", "token_doc"]
