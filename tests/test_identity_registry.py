"""Registry behaviour: address keys resolve, symbol-only lookups refuse loudly."""

from __future__ import annotations

import pytest

from rugbrain.identity.build import build_table
from rugbrain.identity.model import ChainRequired, SymbolOnlyLookup
from rugbrain.identity.registry import IdentityRegistry
from tests.test_identity_build import CHAINS, COINS, PLATFORMS

USDT_ETH = "0xdAC17F958D2ee523a2206206994597C13D831ec7"


@pytest.fixture()
def registry() -> IdentityRegistry:
    return IdentityRegistry(build_table(COINS, PLATFORMS, CHAINS))


def test_address_key_resolves_regardless_of_case(registry: IdentityRegistry) -> None:
    token = registry.require_key(chain_id=1, address=USDT_ETH.upper())

    assert token.coingecko_id == "tether"
    assert token.key == f"1:{USDT_ETH.lower()}"


def test_symbol_only_lookup_refuses_and_quotes_the_ambiguity(
    registry: IdentityRegistry,
) -> None:
    with pytest.raises(SymbolOnlyLookup) as caught:
        registry.require_key(symbol="USDT")

    message = str(caught.value)
    assert "refused" in message
    assert "1 of 3 CoinGecko symbols" in message
    assert "brand" not in message


def test_address_without_chain_is_refused(registry: IdentityRegistry) -> None:
    with pytest.raises(ChainRequired):
        registry.require_key(address=USDT_ETH)


def test_unknown_address_is_a_keyerror_not_a_none_value(
    registry: IdentityRegistry,
) -> None:
    with pytest.raises(KeyError):
        registry.require_key(chain_id=1, address="0xdeadbeef")


def test_by_symbol_returns_every_candidate(registry: IdentityRegistry) -> None:
    hit = registry.by_symbol("usdt")

    assert hit.status == "ambiguous"
    assert hit.token is None
    assert {token.coingecko_id for token in hit.candidates} == {"tether", "usdt0"}
    assert registry.by_symbol("weth").status == "ok"
    assert registry.by_symbol("nope").status == "unknown"


def test_unknown_symbol_with_no_chain_instance_is_unknown(
    registry: IdentityRegistry,
) -> None:
    hit = registry.by_symbol("nch")

    assert hit.status == "unknown"
    assert "no chain-mapped contract" in hit.reason
