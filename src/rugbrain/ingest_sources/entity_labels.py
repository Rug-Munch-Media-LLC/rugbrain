"""Project a label registry into the corpus, so the RAG is familiar with addresses.

WHAT THIS IS
    A read-only projection. It selects attribution rows from whatever registry
    the deployment configures (``rugbrain.entity_config``), renders one document
    per address, and emits ``IngestDoc`` records for the normal chunk/embed
    pipeline. It never writes the registry.

WHY EMBED AN ADDRESS REGISTRY AT ALL
    "Who is this address" is an exact lookup and stays one (see
    ``entity_identity``): nearest-neighbour over identifiers returns a different
    wallet. Embedding answers the OTHER question — "what do we know about
    addresses like this", "which KOLs carry handles that look like this brand",
    "what does our registry say about token creators". That is a semantic
    question over the names and types, and it is the one a vector index is good
    at.

    One document per address keeps every hit attributable, and idempotency comes
    from a content-hashed ``doc_id``.

SCOPE IS A DEPLOYMENT DECISION
    Which entity types to project, and how many rows, come from configuration.
    A full-registry re-embed is hours of the embedding lane for rows nobody asks
    about, so the default is small and explicit rather than "everything".

LANE
    Corpus content, so the corpus lane (its own embedder/dimension per the
    deployment). NOT the memory lane.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any

from rugbrain.entity_config import embed_types, max_rows, table
from rugbrain.ingest_sources.base import IngestDoc, Source

log = logging.getLogger(__name__)

DEFAULT_COLLECTION = "wallet_profiles"

_COLS = "address, chain_id, entity_type, label_type, name, source, confidence"


def _ch_client() -> Any:
    """Registry client or None. Never raises: a projection is best-effort."""
    try:
        from rugbrain.clickhouse_store import get_client
    except ImportError:
        return None
    return get_client()


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _as_float(value: Any) -> float:
    """Float or 0.0. A bad cell must not drop the whole address."""
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _content(fields: dict[str, Any]) -> str:
    """The embedded prose for one address — only the fields that are present.

    Takes the mapped row rather than seven positional arguments: the fields are
    a record, and a caller that must remember their order will eventually get it
    wrong.
    """
    lines = [
        f"Entity registry entry for address {fields['address']} on {fields['chain']}.",
        f"Entity type: {fields['kind']}.",
    ]
    for key, label in (
        ("label", "Label type"),
        ("name", "Known as"),
        ("source", "Attributed by source"),
    ):
        value = fields[key]
        if value and value != "unknown":
            lines.append(f"{label}: {value}.")
    lines.append(f"Attribution confidence: {fields['confidence']:.2f}.")
    return "\n".join(lines)


def row_to_doc(row: tuple[Any, ...]) -> IngestDoc | None:
    """One registry row -> one address-level IngestDoc. Pure, unit-testable."""
    address, chain_id, entity_type, label_type, name, source, confidence = row
    address = str(address or "").strip()
    if len(address) < 10:
        return None
    chain = str(chain_id or "unknown")
    kinds = str(entity_type or "unknown")
    label = str(label_type or "")
    who = str(name or "").strip()
    src = str(source or "")
    conf = _as_float(confidence)
    content = _content(
        {
            "address": address,
            "chain": chain,
            "kind": kinds,
            "label": label,
            "name": who,
            "source": src,
            "confidence": conf,
        }
    )
    return IngestDoc(
        content=content,
        doc_id=f"entity_labels:{chain}:{address}:{_hash(content)}",
        metadata={
            "address": address.lower(),
            "chain": chain,
            "entity_type": kinds,
            "label_type": label,
            "name": who,
            "source": src,
            "confidence": conf,
        },
        doc_type="entity_label",
        source="entity_labels",
        title=(f"{kinds} {who or address}").strip(),
        url="",
    )


class EntityLabelsSource(Source):
    """Project the configured label registry into the corpus. Read-only."""

    name = "entity_labels"
    doc_type = "entity_label"
    default_collection = DEFAULT_COLLECTION
    description = "Label registry projection — address identities by entity type"
    timeout = 60.0

    async def _fetch(self, client: Any, limit: int | None) -> list[IngestDoc]:
        ch = _ch_client()
        if ch is None:
            log.warning("entity_labels_no_clickhouse: driver or credentials missing")
            return []
        cap = min(limit or max_rows(), max_rows())
        types = embed_types()
        placeholders = ", ".join("%(t" + str(i) + ")s" for i in range(len(types)))
        params = {"t" + str(i): t for i, t in enumerate(types)}
        target = table()
        limit_sql = int(cap)
        # S608 answered structurally: the table comes from deployment config (not
        # caller input), entity types are bound as parameters, limit is an int.
        cte = (
            f"SELECT {_COLS} FROM {target} "  # noqa: S608  # nosec B608 - config table, bound params
            f"WHERE entity_type IN ({placeholders}) "
            f"ORDER BY confidence DESC LIMIT {limit_sql}"
        )
        # S608 answered structurally: `target` is deployment config, entity types
        # are bound parameters, and the limit is int()-coerced. No caller text.
        sql = (
            "SELECT address, chain_id, "  # noqa: S608
            "any(entity_type), any(label_type), any(name), "
            "arrayStringConcat(arraySort(groupUniqArray(source)), ','), "
            f"max(confidence) FROM ({cte}) GROUP BY address, chain_id"  # nosec B608 - cte is allowlisted
        )
        try:
            rows = ch.query(sql, parameters=params).result_rows
        except Exception as exc:
            log.warning("entity_labels_fetch_failed: %s", str(exc)[:200])
            return []
        docs = [d for r in rows if (d := row_to_doc(r)) is not None]
        if not docs:
            log.warning("entity_labels_fetch_empty types=%s", ",".join(types))
        else:
            log.info("entity_labels_ok docs=%d", len(docs))
        return docs


__all__ = ["EntityLabelsSource", "row_to_doc"]
