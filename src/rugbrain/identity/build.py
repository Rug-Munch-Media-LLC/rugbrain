"""Build the token identity table from CoinGecko payloads — pure, no network.

Key: ``(chain_id, lower(contract_address))`` -> CoinGecko id, so CoinGecko slugs,
EVM chain ids, DefiLlama ``chain:address`` and DexScreener ``chainId`` fold into
one row. Chain **ids** come from ``asset_platforms[].chain_identifier``; chain
**names** come from ``config/chains.json``, so none is hardcoded here. A platform
without an integer ``chain_identifier`` is written to ``unmapped_platforms`` with
a reason — explicitly unmapped, never guessed. The symbol is a label indexed in
``by_symbol`` and is never a key.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .chains import alias_index, canonical_ids, chain_doc, chain_id_of, chain_label

SCHEMA_VERSION = 1


def _unmapped_rows(
    platforms: Sequence[Mapping[str, Any]], doc: Mapping[str, Any]
) -> list[dict[str, str | None]]:
    """Every platform with no integer chain id, plus the reason it is unmapped."""
    aliases = alias_index(doc)
    rows: list[dict[str, str | None]] = []
    for platform in platforms:
        pid = str(platform.get("id") or "")
        if chain_id_of(platform) is not None:
            continue
        declared = aliases.get(pid.lower())
        rows.append(
            {
                "platform": pid,
                "reason": "no integer chain_identifier",
                "config_chain": str(declared.get("name")) if declared else None,
                "caip2": str(declared.get("caip2")) if declared else None,
            }
        )
    return rows


def build_table(
    coins: Sequence[Mapping[str, Any]],
    platforms: Sequence[Mapping[str, Any]],
    chains_doc: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble the identity table from ``/coins/list`` + ``/asset_platforms``."""
    doc = chain_doc(chains_doc)
    canonical, aliases = canonical_ids(doc), alias_index(doc)
    platform_chain: dict[str, int] = {}
    chain_names: dict[str, str] = {}
    for platform in platforms:
        pid = str(platform.get("id") or "")
        cid = chain_id_of(platform)
        if cid is None or not pid:
            continue
        platform_chain[pid] = cid
        chain_names.setdefault(str(cid), chain_label(pid, cid, aliases, canonical))

    instances: dict[str, dict[str, str]] = {}
    by_coingecko: dict[str, list[str]] = {}
    by_symbol: dict[str, set[str]] = {}
    collisions: list[dict[str, str]] = []
    for coin in coins:
        cgid = str(coin.get("id") or "")
        if not cgid:
            continue
        symbol = str(coin.get("symbol") or "").upper()
        name = str(coin.get("name") or "")
        by_symbol.setdefault(symbol, set()).add(cgid)
        for slug, raw_address in (coin.get("platforms") or {}).items():
            cid = platform_chain.get(str(slug))
            address = str(raw_address or "").strip().lower()
            if cid is None or not address:
                continue
            key = f"{cid}:{address}"
            existing = instances.get(key)
            if existing is not None:
                if existing["coingecko_id"] != cgid:
                    collisions.append(
                        {"key": key, "kept": existing["coingecko_id"], "dropped": cgid}
                    )
                continue
            instances[key] = {
                "coingecko_id": cgid,
                "symbol": symbol,
                "name": name,
                "platform": str(slug),
            }
            by_coingecko.setdefault(cgid, []).append(key)

    ambiguous = sum(1 for ids in by_symbol.values() if len(ids) > 1)
    return {
        "schema_version": SCHEMA_VERSION,
        "chains": chain_names,
        "platforms": platform_chain,
        "unmapped_platforms": _unmapped_rows(platforms, doc),
        "instances": instances,
        "by_coingecko": by_coingecko,
        "by_symbol": {sym: sorted(ids) for sym, ids in by_symbol.items()},
        "collisions": collisions,
        "stats": {
            "coins": len(coins),
            "platforms": len(platforms),
            "platforms_mapped": len(platform_chain),
            "platforms_unmapped": len(platforms) - len(platform_chain),
            "instances": len(instances),
            "coins_without_platform": sum(
                1 for c in coins if not (c.get("platforms") or {})
            ),
            "symbols": len(by_symbol),
            "symbols_ambiguous": ambiguous,
            "address_collisions": len(collisions),
        },
    }


__all__ = ["SCHEMA_VERSION", "build_table"]
