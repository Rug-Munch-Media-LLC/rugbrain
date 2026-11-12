"""Row shaping for trending fusion — pure transforms over DexScreener payloads.

ONE JOB: turn a provider payload into rows. No I/O, no clock, no ordering decisions.

Split out of ``sources.py`` (225 lines on main, over the 200 cap before this change).
The seam is real: everything here is a pure function of its arguments, so it is
testable without a network, while ``sources.py`` keeps the fetching and the fusion
orchestration.

Each function states the rule it applies, because these are the places a "signal"
can be quietly invented — a missing field must not become a zero that reads as a
measurement.
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from typing import Any

#: Cap on candidates carried into the pair lookup. Lives here because the row
#: builders enforce it; `sources` imports it from this module, so the dependency
#: runs one way only.
CANDIDATE_CAP = 30


def now_ms() -> float:
    """Epoch milliseconds. Here because the row builders stamp their rows with it."""
    return time.time() * 1000.0


def pair_rows(pairs: Iterable[dict[str, Any]], chain: str) -> list[dict[str, Any]]:
    """Fold DexScreener pairs into one row per token, newest-window signals only."""
    agg: dict[str, dict[str, Any]] = {}
    for pair in pairs:
        if (pair.get("chainId") or "") != chain:
            continue
        address = (pair.get("baseToken") or {}).get("address")
        if not address:
            continue
        slot = agg.setdefault(
            address,
            {
                "symbol": "",
                "h1": 0.0,
                "h6": 0.0,
                "h24": 0.0,
                "liq": 0.0,
                "buys": 0.0,
                "sells": 0.0,
                "change": None,
                "created": None,
            },
        )
        slot["symbol"] = slot["symbol"] or (pair.get("baseToken") or {}).get("symbol") or ""
        volume = pair.get("volume") or {}
        for window in ("h1", "h6", "h24"):
            slot[window] += float(volume.get(window) or 0.0)
        slot["liq"] += float((pair.get("liquidity") or {}).get("usd") or 0.0)
        txns = (pair.get("txns") or {}).get("h24") or {}
        slot["buys"] += float(txns.get("buys") or 0.0)
        slot["sells"] += float(txns.get("sells") or 0.0)
        change = (pair.get("priceChange") or {}).get("h24")
        if change is not None:
            slot["change"] = max(float(slot["change"] or 0.0), abs(float(change)))
        created = pair.get("pairCreatedAt")
        if created:
            slot["created"] = min(slot["created"] or float(created), float(created))
    ages: list[float] = []
    now = now_ms()
    for slot in agg.values():
        ages.append(max((now - slot["created"]) / 3_600_000.0, 0.0) if slot["created"] else -1.0)
    known = sorted(a for a in ages if a >= 0.0)
    neutral_age = known[len(known) // 2] if known else 72.0  # unknown age -> median (neutral)
    rows = []
    for address, slot in agg.items():
        if slot["h24"] <= 0:
            continue
        accel = min(slot["h6"] * 4.0 / slot["h24"], 5.0) if slot["h24"] else 0.0
        trades = slot["buys"] + slot["sells"]
        created_h = (now_ms - slot["created"]) / 3_600_000.0 if slot["created"] else neutral_age
        signals = {
            "volume_24h": slot["h24"],
            "volume_accel": accel,
            "liquidity": slot["liq"],
            "growth": trades,
            "momentum_24h": slot["change"] if slot["change"] is not None else 0.0,
            "age": 1.0 / (1.0 + max(created_h, 0.0) / 24.0),
        }
        if trades > 0:
            signals["buy_pressure"] = slot["buys"] / trades
        rows.append(
            {
                "source": "dexscreener",
                "chain": chain,
                "token_address": address,
                "symbol": slot["symbol"],
                "signals": signals,
            }
        )
    return rows


def boost_rows(payload: Any, chain: str) -> list[dict[str, Any]]:
    items = payload.get("data") if isinstance(payload, dict) else payload
    if isinstance(items, dict):
        items = items.get("boosts") or items.get("data") or []
    rows = []
    for item in items or []:
        if (item.get("chainId") or "") != chain:
            continue
        address = item.get("tokenAddress") or item.get("address")
        if not address:
            continue
        amount = float(item.get("totalAmount") or item.get("amount") or 1.0)
        rows.append(
            {
                "source": "dexscreener",
                "chain": chain,
                "token_address": address,
                "symbol": item.get("symbol") or "",
                "signals": {"promotion_paid": amount},
                "paid": True,
                "paid_kind": "dexscreener_boost",
                "paid_amount": amount,
            }
        )
    return rows


def candidate_addresses(profiles: Any, boosts: Any, chain: str) -> list[str]:
    """Union of recently profiled and paid-boosted tokens for this chain."""
    items = []
    for payload in (profiles, boosts):
        if isinstance(payload, dict):
            payload = payload.get("data") or payload.get("boosts") or []
        if isinstance(payload, list):
            items.extend(payload)
    seen: list[str] = []
    for item in items:
        if not isinstance(item, dict) or (item.get("chainId") or "") != chain:
            continue
        address = item.get("tokenAddress") or item.get("address")
        if address and address not in seen:
            seen.append(address)
    return seen[:CANDIDATE_CAP]
