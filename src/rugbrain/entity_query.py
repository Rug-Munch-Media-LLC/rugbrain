"""Entity registry reads — the SQL, and nothing else.

ONE JOB: turn an address (or a request for coverage) into rows.

Split out of ``entity_identity`` so the query layer is separate from the types
(``entity_types``) and from the rendering (``entity_service``). A repair to "the
lookup is slow" or "the table moved" touches this file only.

READ-ONLY BY CONSTRUCTION. The registry is owned by the service that writes it;
a second writer is how two systems quietly diverge. Nothing here inserts.

The lookup is an exact primary-key read, never an ANN search: an address is an
identifier, and nearest-neighbour over identifiers returns a *different wallet* —
a wrong answer that looks right. Cost is independent of table size because the
store orders by address first.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any

from .clickhouse_store import get_client, qualified
from .entity_config import table
from .entity_types import EntityLabelRow

log = logging.getLogger("rugbrain.entity_query")

_COLS = (
    "address, chain_id, entity_type, label_type, name, source, provenance, first_seen, confidence"
)


def qualified_table() -> str | None:
    """`db.table` when the configured table passes the store's allowlist."""
    target = table()
    db, _, name = target.rpartition(".")
    return qualified(db or None, name)


def _row(values: Any) -> EntityLabelRow:
    return EntityLabelRow(
        address=str(values[0]),
        chain_id=str(values[1]),
        entity_type=str(values[2]),
        label_type=str(values[3]),
        name=str(values[4]),
        source=str(values[5]),
        provenance=str(values[6]),
        first_seen=str(values[7]),
        confidence=float(values[8] or 0.0),
    )


def fetch_rows(
    address: str, chain: str | None = None, client: Any | None = None
) -> list[EntityLabelRow]:
    """Rows for one address, newest/highest-confidence first. `[]` on any fault.

    "No row" and "no database" both return `[]` on purpose: either way the caller
    must not assert an identity. The difference is logged, because it is an
    operator fact, not something a caller can act on.
    """
    addr = (address or "").strip()
    if not addr:
        return []
    target = qualified_table()
    if target is None:
        return []
    cli = client if client is not None else get_client()
    if cli is None:
        log.warning("entity_query_no_client")
        return []
    where = "address = %(addr)s"
    params: dict[str, Any] = {"addr": addr.lower()}
    if chain:
        where += " AND chain_id = %(chain)s"
        params["chain"] = chain
    sql = (
        f"SELECT {_COLS} FROM {target} TRAILING WHERE {where} "  # noqa: S608  # nosec B608 - allowlisted table, bound params
        "ORDER BY confidence DESC, first_seen DESC LIMIT 50"
    )
    try:
        return [_row(r) for r in cli.query(sql, parameters=params).result_rows]
    except Exception as exc:
        log.warning(
            "entity_query_failed addr_hash=%s: %s",
            hashlib.sha256(addr.encode()).hexdigest()[:12],
            str(exc)[:200],
        )
        return []


def fetch_counts(client: Any | None = None) -> dict[str, int]:
    """Row counts per entity type — the registry's own admission report."""
    target = qualified_table()
    if target is None:
        return {}
    cli = client if client is not None else get_client()
    if cli is None:
        return {}
    # S608 answered structurally: `target` comes from the deployment config and
    # passes the store's allowlist; no caller string reaches the SQL.
    sql = f"SELECT entity_type, count() FROM {target} GROUP BY entity_type"  # noqa: S608  # nosec B608 - allowlisted table, no caller text
    try:
        return {str(r[0]): int(r[1]) for r in cli.query(sql).result_rows}
    except Exception as exc:
        log.warning("entity_counts_failed: %s", str(exc)[:200])
        return {}


__all__ = ["fetch_counts", "fetch_rows", "qualified_table"]
