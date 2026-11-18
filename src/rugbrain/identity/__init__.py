"""Token identity — one registry keyed by ``(chain_id, lower(address))``.

Built from CoinGecko ``/coins/list?include_platform`` + ``/asset_platforms`` so
that CoinGecko slugs, EVM chain ids, DefiLlama ``chain:address`` and DexScreener
``chainId``/``pairAddress`` all fold into one row. The symbol is a label, never a
key.

    table = build_table(fetch.coins, fetch.platforms)
    registry = IdentityRegistry(table)
    registry.require_key(chain_id=1, address="0xdAC17F958D2ee523a2206206994597C13D831ec7")
"""

from __future__ import annotations

from .build import SCHEMA_VERSION, build_table
from .chains import DEFAULT_CHAINS, canonical_ids
from .fetch import SourceFetch, fetch_sources
from .model import ChainRequired, Lookup, SymbolOnlyLookup, TokenInstance
from .registry import IdentityRegistry

__all__ = [
    "DEFAULT_CHAINS",
    "SCHEMA_VERSION",
    "ChainRequired",
    "IdentityRegistry",
    "Lookup",
    "SourceFetch",
    "SymbolOnlyLookup",
    "TokenInstance",
    "build_table",
    "canonical_ids",
    "fetch_sources",
]
