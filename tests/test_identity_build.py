"""Identity table build: address is the key, symbol is only a label."""

from __future__ import annotations

from typing import Any

from rugbrain.identity.build import build_table

CHAINS: dict[str, Any] = {
    "chains": [
        {"name": "ethereum", "caip2": "eip155:1", "aliases": ["eth"]},
        {"name": "arbitrum", "caip2": "eip155:42161", "aliases": ["arbitrum-one"]},
        {"name": "base", "caip2": "eip155:8453", "aliases": []},
        {"name": "tron", "caip2": "tron:0x2b6653dc", "aliases": ["trx"]},
    ]
}

PLATFORMS: list[dict[str, Any]] = [
    {"id": "ethereum", "chain_identifier": 1},
    {"id": "arbitrum-one", "chain_identifier": 42161},
    {"id": "base", "chain_identifier": 8453},
    {"id": "tron", "chain_identifier": None},
    {"id": "solana", "chain_identifier": None},
]

COINS: list[dict[str, Any]] = [
    {
        "id": "tether",
        "symbol": "usdt",
        "name": "Tether",
        "platforms": {
            "ethereum": "0xdAC17F958D2ee523a2206206994597C13D831ec7",
            "tron": "",
        },
    },
    {
        "id": "usdt0",
        "symbol": "usdt",
        "name": "USDT0",
        "platforms": {"arbitrum-one": "0xFd086bC7CD5C481DCC9C85ebE478A1C0b69FCbb9"},
    },
    {
        "id": "weth",
        "symbol": "weth",
        "name": "Wrapped Ether",
        "platforms": {
            "ethereum": "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2",
            "base": "0x4200000000000000000000000000000000000006",
        },
    },
    {"id": "nochain", "symbol": "nch", "name": "No Chain", "platforms": {}},
]


def _table() -> dict[str, Any]:
    return build_table(COINS, PLATFORMS, CHAINS)


def test_address_is_the_key_and_is_lowercased() -> None:
    table = _table()

    assert "1:0xdac17f958d2ee523a2206206994597c13d831ec7" in table["instances"]
    assert (
        table["instances"]["42161:0xfd086bc7cd5c481dcc9c85ebe478a1c0b69fcbb9"][
            "coingecko_id"
        ]
        == "usdt0"
    )


def test_symbol_index_reports_ambiguity_but_never_keys() -> None:
    table = _table()

    assert table["by_symbol"]["USDT"] == ["tether", "usdt0"]
    assert table["stats"]["symbols_ambiguous"] == 1
    assert table["stats"]["instances"] == 4


def test_platform_without_chain_id_is_explicitly_unmapped() -> None:
    table = _table()
    unmapped = {row["platform"]: row for row in table["unmapped_platforms"]}

    assert set(unmapped) == {"tron", "solana"}
    assert unmapped["tron"]["config_chain"] == "tron"
    assert unmapped["tron"]["caip2"] == "tron:0x2b6653dc"
    assert unmapped["solana"]["config_chain"] is None
    assert table["stats"]["platforms_mapped"] == 3


def test_coin_without_a_platform_map_is_counted_not_guessed() -> None:
    table = _table()

    assert table["stats"]["coins_without_platform"] == 1
    assert "nochain" not in table["by_coingecko"]


def test_two_coins_claiming_one_address_are_recorded_as_a_collision() -> None:
    coins = [
        {"id": "a", "symbol": "aaa", "name": "A", "platforms": {"ethereum": "0xAbC"}},
        {"id": "b", "symbol": "bbb", "name": "B", "platforms": {"ethereum": "0xabc"}},
    ]
    table = build_table(coins, PLATFORMS, CHAINS)

    assert table["stats"]["address_collisions"] == 1
    assert table["collisions"][0]["kept"] == "a"
    assert table["instances"]["1:0xabc"]["coingecko_id"] == "a"
