"""One question: of every pool a token trades in, which one describes the TOKEN?"""

from __future__ import annotations


def _liquidity(pair: dict) -> float:
    liq = pair.get("liquidity")
    return float(liq.get("usd") or 0) if isinstance(liq, dict) else 0.0


def best_pair(pairs: list[dict], address: str) -> dict | None:
    """The deepest pool in which `address` is the BASE token, or None.

    BASE, not either side, and DEEPEST, not first. A token appears as the quote side of
    other pools (SOL, USDC), and choosing one of those describes the WRONG token - it
    would hand back the majors' icon and socials for a memecoin. Depth is the tiebreak
    because the deepest pool is the one whose metadata the project actually maintains.

    Verified case: bonk appears in many pools, but only some are BONK-as-base; the icon
    must come from one of those or not at all.
    """
    wanted = address.strip().lower()
    candidates = [
        p
        for p in pairs
        if str((p.get("baseToken") or {}).get("address", "")).strip().lower() == wanted
    ]
    if not candidates:
        return None
    return max(candidates, key=_liquidity)
