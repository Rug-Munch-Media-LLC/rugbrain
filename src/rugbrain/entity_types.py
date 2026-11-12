"""Entity identity — the data types and the pure merge.

ONE JOB: describe what we know about an address, with no I/O.

Split out of ``entity_identity`` so the types and the merge rule can be read --
and unit-tested -- without a ClickHouse client anywhere in the import graph. The
query lives in ``entity_query``; the wiring lives in ``entity_identity``.

The merge is deliberately pure: given the same rows it always produces the same
identity, which is what makes the "unseen is not clean" rule testable rather than
aspirational.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from typing import Any

from .entity_config import SEVERITY_ORDER, severity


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


def risk_of(rows: Iterable[EntityLabelRow]) -> tuple[str, float]:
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
    level, score = risk_of(rows)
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


__all__ = [
    "EntityIdentity",
    "EntityLabelRow",
    "identity_from_rows",
    "risk_of",
]
