"""Turn "what did ETH do last Tuesday" into a keyed query, or refuse.

Resolution runs through the identity table only: ticker -> CoinGecko ids ->
``(chain_id, address)`` instances. If the ticker selects more than one entity the
answer is ``ambiguous`` with the candidates named — never the highest-ranked or
most liquid guess, because a plausible wrong asset is indistinguishable from a
right one once it is a number.

``pair_index`` is the optional third hop (token key -> DEX pair addresses) for
callers that have one; without it the token still resolves and no pair is
invented.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from rugbrain.identity import IdentityRegistry
from rugbrain.identity.model import TokenInstance


@dataclass(frozen=True, slots=True)
class Resolution:
    """What a ticker resolved to, and why."""

    status: str
    symbol: str
    reason: str
    token: TokenInstance | None = None
    pairs: tuple[str, ...] = ()
    candidates: tuple[str, ...] = ()


def resolve_symbol(
    symbol: str,
    registry: IdentityRegistry,
    *,
    chain_id: int | None = None,
    pair_index: Mapping[str, Sequence[str]] | None = None,
) -> Resolution:
    """Resolve *symbol* to one token instance (and pairs), or say it is ambiguous."""
    hit = registry.by_symbol(symbol)
    if hit.status == "unknown":
        return Resolution("unknown", symbol, hit.reason)
    instances = tuple(
        token for token in hit.candidates if chain_id is None or token.chain_id == chain_id
    )
    coins = {token.coingecko_id for token in instances}
    if not coins:
        return Resolution(
            "unknown",
            symbol,
            f"{symbol!r} has no contract mapped on chain_id={chain_id}",
        )
    if len(coins) > 1:
        return _ambiguous_coins(symbol, coins, chain_id)
    token = instances[0]
    if chain_id is None and len(instances) > 1:
        return _ambiguous_chains(symbol, token, instances)
    return _resolved(symbol, token, pair_index)


def _ambiguous_coins(symbol: str, coins: set[str], chain_id: int | None) -> Resolution:
    """Several CoinGecko ids share the ticker: name them, never rank them."""
    names = tuple(sorted(coins))
    scope = "the requested chain" if chain_id is not None else "all mapped chains"
    return Resolution(
        "ambiguous",
        symbol,
        f"{symbol!r} maps to {len(coins)} distinct coins on {scope} "
        f"({', '.join(names[:6])}{' ...' if len(names) > 6 else ''}); "
        "supply the contract address to pick one",
        candidates=names,
    )


def _ambiguous_chains(
    symbol: str, token: TokenInstance, instances: Sequence[TokenInstance]
) -> Resolution:
    """One coin, several chains: the caller must say which contract."""
    chains = tuple(sorted({item.chain_id for item in instances}))
    return Resolution(
        "ambiguous",
        symbol,
        f"{symbol!r} is one coin ({token.coingecko_id}) deployed on {len(chains)} chains "
        f"({', '.join(str(c) for c in chains)}); supply chain_id to pick the contract",
        candidates=(token.coingecko_id,),
    )


def _resolved(
    symbol: str,
    token: TokenInstance,
    pair_index: Mapping[str, Sequence[str]] | None,
) -> Resolution:
    """The single-entity case, plus the optional pair hop."""
    pairs = tuple(str(p) for p in (pair_index or {}).get(token.key, ()))
    if pair_index is not None and not pairs:
        return Resolution(
            "unknown",
            symbol,
            f"{token.key} resolved but no DEX pair is indexed for it",
            token,
        )
    detail = f"{symbol!r} -> {token.coingecko_id} at {token.key}"
    if pairs:
        detail += f" ({len(pairs)} pairs)"
    return Resolution("ok", symbol, detail, token, pairs)


__all__ = ["Resolution", "resolve_symbol"]
