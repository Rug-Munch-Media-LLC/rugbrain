"""Deployment-owned policy for the entity resolver — read, never hardcoded.

WHY THIS MODULE EXISTS
    ``entity_identity`` is published software: a ClickHouse-backed lookup that
    turns an address into an identity. What it must NOT publish is a *method* —
    which table we index, how we tune severity per entity type, which entity
    types we consider worth embedding, or how large the corpus is. Those are
    operator decisions that change with the corpus, and baking them into a
    public module would both leak them and freeze them.

    So this module is the seam: every deployment-specific value arrives from the
    environment (or a YAML path it names), and the defaults here are deliberately
    neutral. A fresh clone gets a working resolver with generic defaults; our
    tuned policy lives in the deployment, not the source tree.

CONFIGURATION
    ENTITY_REGISTRY_TABLE          "<db>.<table>" or "<table>"; default "entity_labels"
    ENTITY_REGISTRY_SEVERITY       path to YAML: {entity_type: {level, score}}
    ENTITY_REGISTRY_EMBED_TYPES    comma-separated entity types to project
    ENTITY_REGISTRY_MAX_ROWS       upper bound for a projection run

    A missing or unreadable YAML path is not an error: the neutral default
    applies and a warning is logged. Silence would be worse — a deployment that
    thinks it loaded a policy it did not is the failure this avoids.
"""

from __future__ import annotations

import logging
import os
from typing import Any

log = logging.getLogger("rugbrain.entity_config")

#: Neutral default: one table, no database qualifier. A deployment overrides it.
DEFAULT_TABLE = "entity_labels"

#: Generic severity ladder. Deliberately NOT a tuned table: a consumer with real
#: label semantics supplies its own through ENTITY_REGISTRY_SEVERITY. The values
#: here are a documented, unremarkable starting point so the function is total.
#: The ladder is TOTAL over the types the registry actually emits.
#:
#: It used to map six types and leave the rest unmapped, so ``contract``,
#: ``stablecoin``, ``exchange``, ``dex``, ``bridge``, ``kol``, ``lending`` and
#: ``oracle`` fell through to the "unknown" default — the SAME level as "we hold no
#: data at all". A benign consensus and an empty registry were therefore
#: indistinguishable, and the only way a caller could tell "this is fine" from
#: "we know nothing" was to read the row list (2026-11-13: USDC is a ``contract``
#: and a ``stablecoin``; both were unmapped).
#:
#: A KNOWN benign classification is ``low``, not ``unknown``: it is a positive fact
#: ("this is an exchange") whose risk contribution is nil. ``unknown`` now means
#: only what it says — no attribution at all.
#:
#: Deployment YAML still overrides any of these via ``ENTITY_REGISTRY_SEVERITY``.
DEFAULT_SEVERITY: dict[str, tuple[str, float]] = {
    # severe — an accusation, so these are the only levels that need corroboration
    "malicious": ("critical", 0.9),
    "sanctioned": ("critical", 0.9),
    "exploiter": ("critical", 0.9),
    "mixer": ("high", 0.7),
    "scam": ("high", 0.7),
    "honeypot": ("high", 0.7),
    "bundler": ("medium", 0.5),
    "mev_bot": ("low", 0.2),
    # benign — a KNOWN classification whose risk contribution is nil
    "contract": ("low", 0.1),
    "stablecoin": ("low", 0.1),
    "token": ("low", 0.1),
    "wallet": ("low", 0.1),
    "exchange": ("low", 0.1),
    "cex": ("low", 0.1),
    "dex": ("low", 0.1),
    "bridge": ("low", 0.1),
    "lending": ("low", 0.1),
    "oracle": ("low", 0.1),
    "liquid_staking": ("low", 0.1),
    "stablecoin_contract": ("low", 0.1),
    "multisig": ("low", 0.1),
    "vc_fund": ("low", 0.1),
    "market_maker": ("low", 0.1),
    "mining": ("low", 0.1),
    "gaming": ("low", 0.1),
    "kol": ("low", 0.1),
    "bot": ("low", 0.1),
    "defi": ("low", 0.1),
    # genuinely no attribution
    "unknown": ("unknown", 0.0),
}

#: Severity ordering, most severe first. Structural, not policy.
SEVERITY_ORDER: tuple[str, ...] = ("critical", "high", "medium", "low", "unknown")

#: Entity types projected into the corpus when the deployment says nothing.
DEFAULT_EMBED_TYPES: tuple[str, ...] = ("wallet",)

#: Bound on a projection run. Small by default so a first run is never a surprise.
DEFAULT_MAX_ROWS = 500


def table() -> str:
    """The entity table identifier, from the environment."""
    return os.getenv("ENTITY_REGISTRY_TABLE", DEFAULT_TABLE).strip() or DEFAULT_TABLE


def _split(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _load_yaml(path: str) -> dict[str, Any] | None:
    """Parsed YAML mapping, or None when absent/unreadable/not a mapping.

    Every failure logs and returns None so the caller falls back to the neutral
    default — a deployment must never think it loaded a policy it did not.
    """
    try:
        import yaml  # lazy: the resolver works without PyYAML installed
    except ImportError:
        log.warning("entity_config_no_yaml: ENTITY_REGISTRY_SEVERITY ignored")
        return None
    try:
        with open(path) as fh:
            loaded = yaml.safe_load(fh) or {}
    except OSError as exc:
        log.warning("entity_config_unreadable path=%s err=%s", path, str(exc)[:120])
        return None
    if not isinstance(loaded, dict):
        log.warning("entity_config_not_a_mapping path=%s", path)
        return None
    return loaded


def _entry(value: Any) -> tuple[str, float] | None:
    """One `{level, score}` mapping -> a validated `(level, score)` pair."""
    if not isinstance(value, dict):
        return None
    level = str(value.get("level") or "unknown")
    if level not in SEVERITY_ORDER:
        log.warning("entity_config_bad_level level=%s", level)
        return None
    try:
        score = float(value.get("score") or 0.0)
    except (TypeError, ValueError):
        score = 0.0
    return level, score


def severity() -> dict[str, tuple[str, float]]:
    """`{entity_type: (level, score)}`; YAML overrides the neutral default."""
    path = os.getenv("ENTITY_REGISTRY_SEVERITY", "").strip()
    loaded = _load_yaml(path) if path else None
    if loaded is None:
        return dict(DEFAULT_SEVERITY)
    merged = dict(DEFAULT_SEVERITY)
    for key, value in loaded.items():
        entry = _entry(value)
        if entry is not None:
            merged[str(key)] = entry
    return merged


def embed_types() -> tuple[str, ...]:
    """Entity types a projection run selects, from the environment."""
    raw = os.getenv("ENTITY_REGISTRY_EMBED_TYPES", "").strip()
    return tuple(_split(raw)) if raw else DEFAULT_EMBED_TYPES


def max_rows() -> int:
    """Upper bound for one projection run."""
    try:
        return max(1, int(os.getenv("ENTITY_REGISTRY_MAX_ROWS", str(DEFAULT_MAX_ROWS))))
    except (TypeError, ValueError):
        return DEFAULT_MAX_ROWS


def describe() -> dict[str, Any]:
    """Effective policy, with no row counts and no source names."""
    return {
        "table": table(),
        "severity_types": sorted(severity()),
        "embed_types": list(embed_types()),
        "max_rows": max_rows(),
    }


__all__ = [
    "DEFAULT_SEVERITY",
    "SEVERITY_ORDER",
    "describe",
    "embed_types",
    "max_rows",
    "severity",
    "table",
]
