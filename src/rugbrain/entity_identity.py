"""Address -> entity identity, resolved from a label registry.

WHAT THIS IS
    A resolver: give it an address, get back everything the registry holds about
    it — entity types, label types, names, contributing sources, and a risk
    posture — plus an honest not-found answer. It is the layer the RAG was
    missing between "we hold attribution rows" and "we can answer who an address
    is".

WHERE THE DATA LIVES IS CONFIGURATION, NOT CODE
    The table, the severity ladder and the projection population all come from
    ``rugbrain.entity_config`` (environment / YAML), because they are deployment
    facts: they differ per install, they change as a corpus grows, and hardcoding
    them would both freeze them and publish an operator's internals from a repo
    that ships publicly. A fresh clone resolves against a neutral single-table
    default and works.

WHY A KEY LOOKUP AND NOT A VECTOR SEARCH
    An address is an identifier. A nearest-neighbour search over identifiers
    returns the *most similar* address, which is a different wallet — a wrong
    answer that looks right. This is therefore an exact primary-key read, and it
    costs the same at any table size because the store orders by address first.

    Embeddings earn their place for the other question ("what do we know about
    addresses like this"), which is a semantic question over the names and types
    — that is ``ingest_sources/entity_labels.py``, a separate concern.

READ-ONLY BY CONSTRUCTION
    Nothing here writes. Attribution rows are produced by whoever owns the
    registry (an external write funnel, not this repo), and this module treats
    that table as an input. A second writer is how two systems quietly diverge.

THE ONE RULE WORTH REPEATING
    ``found=False`` means "we hold no attribution for this address". It does NOT
    mean clean. Every rendering of a miss in this module says so in the payload,
    because a consumer that reads silence as safety is making a claim the data
    cannot support.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from typing import Any

from .clickhouse_store import get_client, qualified
from .entity_config import SEVERITY_ORDER, severity, table

log = logging.getLogger("rugbrain.entity_identity")

#: Columns read from a registry row. The schema is the registry's contract; a
#: deployment with extra columns simply does not project them.
_COLS = (
    "address, chain_id, entity_type, label_type, name, source, provenance, first_seen, confidence"
)


@dataclass
class EntityLabelRow:
    """One attribution row, as stored."""

    address: str
    chain_id: str
    entity_type: str
    label_type: str
    name: str
    source: str
    provenance: str
    first_seen: str
    confidence: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EntityIdentity:
    """Everything the registry holds about one address, merged across sources."""

    address: str
    chain_id: str = ""
    entity_types: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    risk_level: str = "unknown"
    risk_score: float = 0.0
    rows: list[EntityLabelRow] = field(default_factory=list)
    found: bool = False

    @property
    def is_kol(self) -> bool:
        return "kol" in self.entity_types

    @property
    def is_creator(self) -> bool:
        return "token_creator" in self.labels

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["rows"] = [r.to_dict() for r in self.rows]
        out["is_kol"] = self.is_kol
        return out

    def summary(self) -> str:
        """One paragraph a prompt can carry, or a plain 'never seen' claim."""
        if not self.found:
            return (
                f"Address {self.address}: never seen. This is NOT a clean verdict —"
                " we hold no attribution for it."
            )
        who = ", ".join(self.names[:3]) if self.names else "unnamed"
        kinds = ", ".join(self.entity_types) or "unclassified"
        n = len(self.sources)
        return (
            f"Address {self.address} ({self.chain_id or 'unknown chain'}): {kinds} —"
            f" labels: {who}; known to {n} source(s); risk {self.risk_level} "
            f"({self.risk_score:.2f})."
        )


def _risk_of(rows: Iterable[EntityLabelRow]) -> tuple[str, float]:
    """Worst severity any row implies, using the deployment's ladder."""
    ladder = severity()
    worst = "unknown"
    score = 0.0
    for row in rows:
        level, value = ladder.get(row.entity_type, ("unknown", 0.0))
        if SEVERITY_ORDER.index(level) < SEVERITY_ORDER.index(worst):
            worst = level
        score = max(score, value)
    return worst, score


def identity_from_rows(address: str, rows: list[EntityLabelRow]) -> EntityIdentity:
    """Merge label rows into one identity. Pure — no I/O, unit-testable."""
    if not rows:
        return EntityIdentity(address=address)
    level, score = _risk_of(rows)
    return EntityIdentity(
        address=address,
        chain_id=next((r.chain_id for r in rows if r.chain_id), ""),
        entity_types=sorted({r.entity_type for r in rows if r.entity_type}),
        labels=sorted({r.label_type for r in rows if r.label_type}),
        names=[r.name for r in rows if r.name],
        sources=sorted({r.source for r in rows if r.source}),
        risk_level=level,
        risk_score=score,
        rows=rows,
        found=True,
    )


def _qualified_table() -> str | None:
    """`db.table` when the configured table passes the store's allowlist."""
    target = table()
    db, _, name = target.rpartition(".")
    return qualified(db or None, name)


def resolve_identity(
    address: str, chain: str | None = None, client: Any | None = None
) -> EntityIdentity:
    """One address -> its merged identity. Never raises; degrades to not-found.

    "No row" and "no database" are reported the same way on purpose: both mean
    the caller must not assert an identity. The difference is logged, not
    returned, because a caller that read it would have to handle a case it
    cannot act on.
    """
    addr = (address or "").strip()
    if not addr:
        return EntityIdentity(address="")
    target = _qualified_table()
    if target is None:
        return EntityIdentity(address=addr)
    cli = client if client is not None else get_client()
    if cli is None:
        log.warning("entity_identity_no_client")
        return EntityIdentity(address=addr)
    where = "address = %(addr)s"
    params: dict[str, Any] = {"addr": addr.lower()}
    if chain:
        where += " AND chain_id = %(chain)s"
        params["chain"] = chain
    sql = (
        f"SELECT {_COLS} FROM {target} TRAILING WHERE {where} "  # noqa: S608 - allowlisted table
        "ORDER BY confidence DESC, first_seen DESC LIMIT 50"
    )
    try:
        result = cli.query(sql, parameters=params).result_rows
    except Exception as exc:
        log.warning(
            "entity_identity_failed addr_hash=%s: %s",
            hashlib.sha256(addr.encode()).hexdigest()[:12],
            str(exc)[:200],
        )
        return EntityIdentity(address=addr)
    rows = [
        EntityLabelRow(
            address=str(r[0]),
            chain_id=str(r[1]),
            entity_type=str(r[2]),
            label_type=str(r[3]),
            name=str(r[4]),
            source=str(r[5]),
            provenance=str(r[6]),
            first_seen=str(r[7]),
            confidence=float(r[8] or 0.0),
        )
        for r in result
    ]
    return identity_from_rows(addr, rows)


def entity_counts(client: Any | None = None) -> dict[str, int]:
    """Row counts per entity type — the registry's own admission report."""
    target = _qualified_table()
    if target is None:
        return {}
    cli = client if client is not None else get_client()
    if cli is None:
        return {}
    sql = f"SELECT entity_type, count() FROM {target} GROUP BY entity_type"  # noqa: S608 - allowlisted
    try:
        return {str(r[0]): int(r[1]) for r in cli.query(sql).result_rows}
    except Exception as exc:
        log.warning("entity_counts_failed: %s", str(exc)[:200])
        return {}


__all__ = [
    "EntityIdentity",
    "EntityLabelRow",
    "entity_counts",
    "identity_from_rows",
    "resolve_identity",
]
