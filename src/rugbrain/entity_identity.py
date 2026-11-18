"""Entity identity — the public facade. Composes `entity_query` + `entity_types`.

ONE JOB: give a caller one function that answers "who is this address", from
three collaborators that each do one thing:

    entity_config   deployment policy (table, severity ladder, bounds)
    entity_query    the SQL read (rows for an address, or coverage counts)
    entity_types    the types and the pure merge

Nothing is duplicated here. This module exists so a caller imports ONE name and
does not reach for the layer beneath it — which is what keeps the read path from
being re-implemented at a call site.

WHY A KEY LOOKUP, NOT A VECTOR SEARCH
    An address is an identifier. Nearest-neighbour over identifiers returns the
    most similar address, which is a different wallet. Cost is independent of
    table size because the store orders by address first.

THE ONE RULE
    `found=False` means "we hold no attribution for this address". It does NOT
    mean clean, and every rendering of a miss says so in the payload.
"""

from __future__ import annotations

from typing import Any

from .entity_query import fetch_counts, fetch_rows
from .entity_types import EntityIdentity, EntityLabelRow, identity_from_rows, risk_of

__all__ = [
    "EntityIdentity",
    "EntityLabelRow",
    "entity_counts",
    "identity_from_rows",
    "resolve_identity",
    "risk_of",
]


def resolve_identity(
    address: str, chain: str | None = None, client: Any | None = None
) -> EntityIdentity:
    """One address -> its merged identity. Never raises; degrades to not-found."""
    addr = (address or "").strip()
    if not addr:
        return EntityIdentity(address="")
    return identity_from_rows(addr, fetch_rows(addr, chain=chain, client=client))


def entity_counts(client: Any | None = None) -> dict[str, int]:
    """Coverage by entity type."""
    return fetch_counts(client=client)
