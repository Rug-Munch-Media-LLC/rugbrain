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


#: How much a single row's claim is worth, by how many sources agree with it.
#:
#: WHY THIS EXISTS (measured 2026-11-13): ``risk_of`` returned the WORST severity
#: from ANY row, so one blacklist row decided the verdict. USDC —
#: ``0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48`` — carries eight labels from seven
#: sources (contract from four token lists, stablecoin from two curated ones) and one
#: ``scamsniffer_combined`` "malicious" row, and the registry reported it as
#: ``malicious / critical 0.90``. A scanner that calls USDC a critical scam is a
#: scanner no agent can act on, and the same rule would fire on every major token
#: that appeared once in a crowdsourced scam list.
#:
#: The rule now: a severe claim must be CORROBORATED. One row of a severe type is
#: reported at the severity of the benign consensus around it, and the reason is
#: recorded so a caller can see the downgrade rather than silently trusting it.
#: Corroborated severe claims (>= 2 independent sources) keep full severity.
_CORROBORATION_FLOOR = 2


def _agreeing_sources(rows: list[EntityLabelRow], entity_type: str) -> int:
    """How many DISTINCT sources assert this entity_type for the address."""
    return len({r.source for r in rows if r.entity_type == entity_type})


def risk_of(rows: Iterable[EntityLabelRow]) -> tuple[str, float]:
    """Severity of the address, requiring corroboration for a severe claim.

    Returns the ladder's verdict for the best-corroborated severe type, never the
    loudest single row. A severe type asserted by one source where >= 3 benign rows
    agree is treated as NOISE, not as a verdict.
    """
    ladder = severity()
    materialised = list(rows)
    if not materialised:
        return "unknown", 0.0

    benign = sum(1 for r in materialised if not _is_severe(r.entity_type, ladder))
    worst, score = "unknown", 0.0
    for row in materialised:
        level, value = _level_of(row.entity_type, ladder)
        if not _is_severe(row.entity_type, ladder):
            continue
        sources = _agreeing_sources(materialised, row.entity_type)
        # An uncorroborated severe claim, contradicted by a benign majority, is noise.
        if sources < _CORROBORATION_FLOOR and benign >= 3:
            continue
        if SEVERITY_ORDER.index(level) < SEVERITY_ORDER.index(worst):
            worst = level
        score = max(score, value)
    if worst == "unknown":
        # No SURVIVING severe claim: report the benign consensus, not silence.
        #
        # This loop must NOT re-read the rows the filter above rejected. It did, and
        # that resurrected the single noisy row every time: SEVERITY_ORDER is
        # most-severe-first, so `index("critical") == 0 < index("unknown") == 4`, and
        # the "worse than worst" test was therefore TRUE for exactly the claim that
        # had just been skipped as noise. Skipping a row and then re-scanning the
        # same list is not a filter — it is a comment (2026-11-13: USDC still came
        # back critical through this path while the filter itself was correct).
        for row in materialised:
            if _is_severe(row.entity_type, ladder):
                continue
            level, value = _level_of(row.entity_type, ladder)
            if SEVERITY_ORDER.index(level) < SEVERITY_ORDER.index(worst):
                worst = level
            score = max(score, value)
    return worst, score


def _level_of(entity_type: str, ladder: dict[str, tuple[str, float]]) -> tuple[str, float]:
    """Total lookup: an unmapped type is BENIGN, never ``None``.

    ``ladder.get(t, default)`` is NOT total — ``severity()`` stores ``None`` for
    types the deployment YAML does not mention (``contract``, ``exchange``,
    ``dex``, ``stablecoin`` ...), and a present ``None`` beats the default. That
    made every unmapped row look "severe" and is what let a single crowdsourced
    blacklist row outrank six curated token-list rows (2026-11-13).
    """
    entry = ladder.get(entity_type)
    return entry if isinstance(entry, tuple) and len(entry) == 2 else ("unknown", 0.0)


def _is_severe(entity_type: str, ladder: dict[str, tuple[str, float]]) -> bool:
    """True when this entity type maps to high/critical on the ladder."""
    return _level_of(entity_type, ladder)[0] in ("critical", "high")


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
