"""Execute a point-in-time read over parquet with an in-memory DuckDB.

Read-only by construction: the only statement issued is the ``SELECT`` built by
:func:`rugbrain.pit.asof.asof_sql`, over a source this module builds from a glob
(quoted, never concatenated raw).

An as-of probe with no row at or before the requested time returns ``unknown`` —
a NULL value and NULL ``event_at``. It never falls back to the nearest later row.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import duckdb

from .asof import _ident, asof_sql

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
    fields: Sequence[str] = ("close",),
    key: str = "token",
    ts: str = "ts",
    known_at: datetime | str | None = None,
) -> list[AsOfRow]:
    """Answer every probe as-of its timestamp, or raise if the snapshot is ambiguous.

    Raises :class:`AmbiguousSnapshot` when a duplicate ``(entity, ts)`` group could
    not be separated by ``_seq`` or ``_ingested_at`` — the alternative, picking a
    row by physical order, would return a number that changes when the file is
    rewritten.
    """
    columns = [_ident(f) for f in fields]
    sql = asof_sql(
        source=_source(glob),
        probes=probes,
        fields=columns,
        key=key,
        ts=ts,
        known_at=known_at,
    )
    con = duckdb.connect()
    try:
        cursor = con.execute(sql)
        names = [desc[0] for desc in cursor.description or ()]
        rows = cursor.fetchall()
    finally:
        con.close()

    out: list[AsOfRow] = []
    for row in rows:
        record = dict(zip(names, row, strict=True))
        event_at = record["event_at"]
        seq, ingested = record["pit_seq"], record["pit_ingested"]
        dups = int(record["pit_dups"] or 0)
        if event_at is not None and dups > 1 and seq is None and ingested is None:
            raise AmbiguousSnapshot(
                f"{record['entity_key']} has {dups} rows at one timestamp with no _seq or "
                "_ingested_at to break the tie: the as-of answer is undefined"
            )
        tie = "unique" if dups <= 1 else ("_seq" if seq is not None else "_ingested_at")
        out.append(
            AsOfRow(
                entity=str(record["entity_key"]),
                as_of=str(record["as_of"]),
                event_at=str(event_at) if event_at is not None else None,
                values={name: record[name] for name in columns},
                dups=dups,
                tie=tie,
                status="ok" if event_at is not None else "unknown",
            )
        )
    return out


__all__ = ["AmbiguousSnapshot", "AsOfRow", "query_as_of"]
