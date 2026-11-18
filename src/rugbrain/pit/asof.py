"""Build the ``ASOF JOIN`` SQL — one job, no connection.

The source is a trusted SQL fragment (``read_parquet(...)`` or a view) produced
by :mod:`rugbrain.pit.duck`; column names are validated as identifiers so they
cannot carry SQL, and probe values are quoted. See the package docstring for the
tie-break rule this query enforces.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

ASOF_TIEBREAK: tuple[str, ...] = ("_seq", "_ingested_at")
_TS_FMT = "%Y-%m-%d %H:%M:%S"
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _ident(name: str) -> str:
    """Return *name* if it is a bare identifier, else raise ValueError."""
    if not _IDENT.match(name):
        raise ValueError(f"not a column identifier: {name!r}")
    return name


def _literal(value: str) -> str:
    """Quote a string literal for DuckDB (single quotes doubled)."""
    return "'" + str(value).replace("'", "''") + "'"


def _timestamp(value: datetime | str) -> str:
    """Render an as-of bound as ``TIMESTAMP '...'`` in UTC."""
    if isinstance(value, datetime):
        stamp = value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value
        return f"TIMESTAMP '{stamp.strftime(_TS_FMT)}'"
    return f"TIMESTAMP '{_literal(str(value))}'"


@dataclass(frozen=True, slots=True)
class AsOfSpec:
    """The optional knobs of one as-of read; the defaults are the common case."""

    fields: Sequence[str] = ("close",)
    key: str = "token"
    ts: str = "ts"
    known_at: datetime | str | None = None


def asof_sql(
    source: str,
    probes: Sequence[tuple[str, datetime | str]],
    spec: AsOfSpec = AsOfSpec(),
) -> str:
    """Return the query that answers every ``(entity, as_of)`` probe exactly.

    ``probes`` are ``(entity_key, as_of)`` pairs. Each result row carries the
    value columns, the row's own ``event_at`` (so the caller can see *when* the
    answer was true) and ``pit_dups``/``pit_seq``/``pit_ingested`` so the tie-break
    can be audited rather than assumed.
    """
    if not probes:
        raise ValueError("probes must not be empty")
    if not spec.fields:
        raise ValueError("fields must not be empty")
    entity, stamp = _ident(spec.key), _ident(spec.ts)
    selected = ",\n         ".join(_ident(f) for f in spec.fields)
    prefixed = ",\n       ".join(f"s.{_ident(f)}" for f in spec.fields)
    values = ",\n    ".join(f"({_literal(e)}, {_timestamp(a)})" for e, a in probes)
    where = ""
    if spec.known_at is not None:
        where = f"\n  WHERE _ingested_at <= {_timestamp(spec.known_at)}"
    # nosec B608 — bandit attaches the directive to the flagged NODE, which for a
    # multi-line concatenated literal is the literal itself, not the `return`
    # above it. On the return line it suppressed nothing while reading as reviewed.
    return (
        "WITH ranked AS (\n"  # nosec B608  # noqa: S608
        f"  SELECT {entity} AS entity_key,\n"
        f"         {stamp} AS event_at,\n"
        f"         {selected},\n"
        "         _seq AS pit_seq,\n"
        "         _ingested_at AS pit_ingested,\n"
        f"         row_number() OVER (PARTITION BY {entity}, {stamp}\n"
        "           ORDER BY _seq DESC NULLS LAST, _ingested_at DESC NULLS LAST) AS pit_rn,\n"
        f"         count(*) OVER (PARTITION BY {entity}, {stamp}) AS pit_dups\n"
        f"  FROM {source}{where}\n"
        "), snap AS (SELECT * FROM ranked WHERE pit_rn = 1),\n"
        "probes(entity_key, as_of) AS (VALUES\n    "
        f"{values}\n"
        ")\n"
        "SELECT p.entity_key,\n"
        "       p.as_of,\n"
        "       s.event_at,\n"
        f"       {prefixed},\n"
        "       coalesce(s.pit_dups, 0) AS pit_dups,\n"
        "       s.pit_seq,\n"
        "       s.pit_ingested\n"
        "FROM probes AS p\n"
        "ASOF LEFT JOIN snap AS s\n"
        "  ON p.entity_key = s.entity_key AND p.as_of >= s.event_at\n"
        "ORDER BY p.entity_key, p.as_of"
    )


__all__ = ["ASOF_TIEBREAK", "AsOfSpec", "asof_sql"]
