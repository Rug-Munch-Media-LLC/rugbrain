"""Resolver behaviour on the three tickers that break naive symbol lookups."""

from __future__ import annotations

import pytest

from rugbrain.identity.build import build_table
from rugbrain.identity.registry import IdentityRegistry
from rugbrain.pit.resolver import resolve_symbol
from tests.test_identity_build import CHAINS, COINS, PLATFORMS

WETH_ETH = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"


@pytest.fixture()
def registry() -> IdentityRegistry:
    return IdentityRegistry(build_table(COINS, PLATFORMS, CHAINS))


def test_multi_coin_ticker_is_ambiguous_never_a_guess(
    registry: IdentityRegistry,
) -> None:
    for symbol in ("USDT", "usdt"):
        result = resolve_symbol(symbol, registry)
        assert result.status == "ambiguous"
        assert result.token is None
        assert set(result.candidates) == {"tether", "usdt0"}


def test_chain_filter_can_single_out_a_coin(registry: IdentityRegistry) -> None:
    result = resolve_symbol("USDT", registry, chain_id=1)

    assert result.status == "ok"
    assert result.token is not None
    assert result.token.coingecko_id == "tether"


def test_one_coin_on_several_chains_asks_for_the_chain(
    registry: IdentityRegistry,
) -> None:
    result = resolve_symbol("WETH", registry)

    assert result.status == "ambiguous"
    assert "2 chains" in result.reason
    assert resolve_symbol("WETH", registry, chain_id=1).token is not None


def test_pairs_come_from_the_index_and_are_never_invented(
    registry: IdentityRegistry,
) -> None:
    index = {f"1:{WETH_ETH.lower()}": ["0xpair-one", "0xpair-two"]}

    with_index = resolve_symbol("WETH", registry, chain_id=1, pair_index=index)
    without = resolve_symbol("WETH", registry, chain_id=1)

    assert with_index.pairs == ("0xpair-one", "0xpair-two")
    assert without.pairs == ()
    assert (
        resolve_symbol("WETH", registry, chain_id=1, pair_index={}).status == "unknown"
    )
