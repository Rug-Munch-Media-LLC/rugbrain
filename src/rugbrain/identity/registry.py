"""Read the identity table: address-keyed lookups, symbol lookups that refuse.

The symbol index exists to *report* ambiguity, never to resolve an asset. Any
caller that needs one token must supply ``(chain_id, address)``; anything else
raises :class:`~rugbrain.identity.model.SymbolOnlyLookup` with the live count of
colliding tickers, so the refusal explains itself.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .model import ChainRequired, Lookup, SymbolOnlyLookup, TokenInstance


class IdentityRegistry:
    """Address-keyed token registry loaded from a ``build_table`` payload."""

    def __init__(self, table: Mapping[str, Any]) -> None:
        self._table = table
        self._instances: dict[str, TokenInstance] = {}
        for key, row in (table.get("instances") or {}).items():
            chain_id, _, address = str(key).partition(":")
            self._instances[str(key)] = TokenInstance(
                coingecko_id=str(row["coingecko_id"]),
                symbol=str(row["symbol"]),
                name=str(row["name"]),
                platform=str(row["platform"]),
                chain_id=int(chain_id),
                address=address,
            )
        self._by_symbol: dict[str, tuple[str, ...]] = {
            str(sym).upper(): tuple(ids)
            for sym, ids in (table.get("by_symbol") or {}).items()
        }
        self._by_coingecko: dict[str, tuple[str, ...]] = {
            str(cgid): tuple(keys)
            for cgid, keys in (table.get("by_coingecko") or {}).items()
        }
        self._chains: dict[int, str] = {
            int(cid): str(name) for cid, name in (table.get("chains") or {}).items()
        }

    @classmethod
    def load(cls, path: str | Path) -> IdentityRegistry:
        """Load a table written by the builder (JSON, UTF-8)."""
        raw: Mapping[str, Any] = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(raw)

    def lookup(self, chain_id: int, address: str) -> TokenInstance | None:
        """Return the instance for ``(chain_id, address)``, or None when unknown."""
        return self._instances.get(f"{int(chain_id)}:{str(address).strip().lower()}")

    def require_key(
        self,
        *,
        chain_id: int | None = None,
        address: str | None = None,
        symbol: str | None = None,
    ) -> TokenInstance:
        """Resolve a token, refusing anything that is not an address key.

        ``symbol`` is accepted only to make the error message specific; it never
        participates in resolution.
        """
        if not address:
            stats = self.stats()
            raise SymbolOnlyLookup(
                symbol,
                f"{stats['symbols_ambiguous']} of {stats['symbols']} CoinGecko symbols map to "
                "more than one coin, so a ticker selects a set of assets, not one asset",
            )
        if chain_id is None:
            raise ChainRequired(address)
        token = self.lookup(chain_id, address)
        if token is None:
            raise KeyError(f"no identity row for chain_id={chain_id} address={address}")
        return token

    def by_symbol(self, symbol: str) -> Lookup:
        """All instances carrying *symbol*; ``ambiguous`` when >1 coin matches."""
        ids = self._by_symbol.get(str(symbol).strip().upper(), ())
        candidates = tuple(
            token
            for cgid in ids
            for key in self._by_coingecko.get(cgid, ())
            if (token := self._instances.get(key))
        )
        if not ids:
            return Lookup("unknown", f"symbol {symbol!r} is not in the CoinGecko index")
        if len(ids) > 1:
            return Lookup(
                "ambiguous",
                f"symbol {symbol!r} maps to {len(ids)} distinct coins: {', '.join(ids[:6])}"
                + (" ..." if len(ids) > 6 else ""),
                candidates,
            )
        if not candidates:
            return Lookup(
                "unknown",
                f"symbol {symbol!r} resolves to {ids[0]}, which has no chain-mapped contract",
            )
        return Lookup(
            "ok", f"symbol {symbol!r} maps to exactly one coin ({ids[0]})", candidates
        )

    def by_coingecko(self, coingecko_id: str) -> tuple[TokenInstance, ...]:
        """Every chain-mapped instance of one CoinGecko asset."""
        return tuple(
            token
            for key in self._by_coingecko.get(str(coingecko_id), ())
            if (token := self._instances.get(key))
        )

    def chain_name(self, chain_id: int) -> str | None:
        """Canonical name for an EVM chain id, or None when the id is not mapped."""
        return self._chains.get(int(chain_id))

    def stats(self) -> dict[str, int]:
        """The builder's counts, plus what this instance actually loaded."""
        counts = {str(k): int(v) for k, v in (self._table.get("stats") or {}).items()}
        counts["instances_loaded"] = len(self._instances)
        return counts


__all__ = ["IdentityRegistry"]
