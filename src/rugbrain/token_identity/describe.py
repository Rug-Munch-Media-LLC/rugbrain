"""One question: given one pair, what is this token's identity record?"""

from __future__ import annotations

from rugbrain.token_identity.boost_of import boost_of
from rugbrain.token_identity.icon_of import icon_of
from rugbrain.token_identity.links_of import links_of


def describe(pair: dict) -> dict:
    """The identity record for the BASE token of one pair.

    Every field is either published by the token's project or absent. Nothing is
    inferred, substituted or defaulted to a placeholder: `icon` is None rather than a
    generic image because a wrong icon is worse than an honest monogram.
    """
    base = pair.get("baseToken") or {}
    return {
        "chain": pair.get("chainId"),
        "address": base.get("address"),
        "symbol": base.get("symbol"),
        "name": base.get("name"),
        "icon": icon_of(pair),
        "links": links_of(pair),
        "boost_amount": boost_of(pair),
        "dex": pair.get("dexId"),
        "pair_address": pair.get("pairAddress"),
        "pair_url": pair.get("url"),
        "liquidity_usd": float((pair.get("liquidity") or {}).get("usd") or 0),
    }
