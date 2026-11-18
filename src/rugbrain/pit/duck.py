"""Execute a point-in-time read over parquet with an in-memory DuckDB.

Read-only by construction: the only statement issued is the ``SELECT`` built by
:func:`rugbrain.pit.asof.asof_sql`, over a source this module builds from a glob
(quoted, never concatenated raw).

An as-of probe with no row at or before the requested time returns ``unknown`` —
a NULL value and NULL ``event_at``. It never falls back to the nearest later row.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import duckdb

from .asof import AsOfSpec, _ident, asof_sql

_URI_SAFE = re.compile(r"^[A-Za-z0-9_./*?=&:@+-]+$")


class AmbiguousSnapshot(RuntimeError):
    """Two rows share ``(entity, ts)`` and no tie-break column separates them."""


@dataclass(frozen=True, slots=True)
class AsOfRow:
    """One answer: the value that was true at ``as_of``, and when it was true."""

    entity: str
    as_of: str
    event_at: str | None
    values: dict[str, Any]
    dups: int
    tie: str
    status: str


def _source(glob: str) -> str:
    """Build ``read_parquet('<glob>')`` from a single validated URI/glob."""
    if not glob or not _URI_SAFE.match(glob):
        raise ValueError(f"unsupported parquet glob: {glob!r}")
    return "read_parquet('" + glob.replace("'", "''") + "')"


def query_as_of(
    glob: str,
    probes: Sequence[tuple[str, datetime | str]],
    *,
    spec: AsOfSpec = AsOfSpec(),
) -> list[AsOfRow]:
    """Answer every probe as-of its timestamp, or raise if the snapshot is ambiguous.

    Raises :class:`AmbiguousSnapshot` when a duplicate ``(entity, ts)`` group could
    not be separated by ``_seq`` or ``_ingested_at`` — the alternative, picking a
    row by physical order, would return a number that changes when the file is
    rewritten.
    """
    columns = [_ident(f) for f in spec.fields]
    names, rows = _run(asof_sql(_source(glob), probes, spec))
    return [_row(dict(zip(names, row, strict=True)), columns) for row in rows]


def _run(sql: str) -> tuple[list[str], list[tuple[Any, ...]]]:
    """Run one SELECT in a throwaway in-memory DuckDB; return column names and rows."""
    con = duckdb.connect()
    try:
        cursor = con.execute(sql)
        names = [desc[0] for desc in cursor.description or ()]
        return names, cursor.fetchall()
    finally:
        con.close()


def _row(record: Mapping[str, Any], columns: Sequence[str]) -> AsOfRow:
    """Map one result row, refusing a tie the snapshot cannot resolve."""
    event_at = record["event_at"]
    seq, ingested = record["pit_seq"], record["pit_ingested"]
    dups = int(record["pit_dups"] or 0)
    if event_at is not None and dups > 1 and seq is None and ingested is None:
        raise AmbiguousSnapshot(
            f"{record['entity_key']} has {dups} rows at one timestamp with no _seq or "
            "_ingested_at to break the tie: the as-of answer is undefined"
        )
    tie = "unique" if dups <= 1 else ("_seq" if seq is not None else "_ingested_at")
    return AsOfRow(
        entity=str(record["entity_key"]),
        as_of=str(record["as_of"]),
        event_at=str(event_at) if event_at is not None else None,
        values={name: record[name] for name in columns},
        dups=dups,
        tie=tie,
        status="ok" if event_at is not None else "unknown",
    )


__all__ = ["AmbiguousSnapshot", "AsOfRow", "query_as_of"]
