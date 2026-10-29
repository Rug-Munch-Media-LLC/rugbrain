"""Immutable value types for the token identity table.

Deliberately free of I/O and registry state so the builder, the registry and the
resolver share one definition of "a token instance".

A token instance is identified by ``(chain_id, lower(contract_address))``. The
ticker is carried as a *label* only: 2 649 of the 17 512 distinct CoinGecko
symbols (15.1 %) map to more than one coin (USDT 49, WETH 64, WBTC 37, PEPE 21),
so a symbol can select a set but never an asset.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Status = Literal["ok", "ambiguous", "unknown"]


class SymbolOnlyLookup(ValueError):
    """A caller tried to identify a token without a contract key.

    Carries the reason it was refused so the message can quote live counts
    instead of a hardcoded claim.
    """

    def __init__(self, symbol: str | None, reason: str) -> None:
        self.symbol = symbol
        self.reason = reason
        super().__init__(
            f"symbol-only lookup refused for {symbol!r}: {reason} "
            "— key by (chain_id, contract_address) instead"
        )


class ChainRequired(ValueError):
    """A contract address was supplied without the chain it lives on.

    The same address exists on many chains (a router or a vanity deployment),
    so an address alone does not identify one token.
    """

    def __init__(self, address: str) -> None:
        self.address = address
        super().__init__(
            f"chain_id is required for address {address!r}: the same address can exist on "
            "several chains, so (chain_id, address) is the key"
        )


@dataclass(frozen=True, slots=True)
class TokenInstance:
    """One on-chain instance of a CoinGecko asset."""

    coingecko_id: str
    symbol: str
    name: str
    platform: str
    chain_id: int
    address: str

    @property
    def key(self) -> str:
        """The primary key: ``"<chain_id>:<lower(address)>"``."""
        return f"{self.chain_id}:{self.address}"


@dataclass(frozen=True, slots=True)
class Lookup:
    """Result of a symbol lookup — a set of candidates, never a silent pick."""

    status: Status
    reason: str
    candidates: tuple[TokenInstance, ...] = ()

    @property
    def token(self) -> TokenInstance | None:
        """The one instance, or None when the lookup is not ``ok`` or spans chains."""
        return (
            self.candidates[0]
            if self.status == "ok" and len(self.candidates) == 1
            else None
        )


__all__ = ["ChainRequired", "Lookup", "Status", "SymbolOnlyLookup", "TokenInstance"]
