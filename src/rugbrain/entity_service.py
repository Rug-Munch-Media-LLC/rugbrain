"""Entity registry service — the one place a caller asks "who is this address".

WHY THIS MODULE EXISTS
    Two callers need the same answer with different envelopes: the HTTP route
    (``routes/entity.py``) needs a cacheable JSON body with an honest 404, and
    the MCP tool (``rugbrain_wallet_profile``) needs a dict it can merge into a
    larger investigation result. Putting the shaping in either caller gives two
    copies of the "unseen is not clean" rule — the exact drift this fleet keeps
    paying for. So the rule lives here, once, and both callers render it.

LAYERING (the contract, stated so a refactor cannot quietly break it)

    the label registry (deployment-configured table)   <- owned elsewhere
        ^ read-only, exact-match, key-prefix scan
    rugbrain.entity_identity.resolve_identity  <- the bridge (row -> EntityIdentity)
        ^
    rugbrain.entity_service                    <- THIS: verdict wording + coverage
        ^                     ^
    routes/entity.py      rugbrain_mcp/tools_intel.py

    Nothing here writes. Attribution is produced by the service that owns the
    registry; a second writer is how two systems quietly diverge.

THE RULE THIS MODULE ENFORCES
    ``found=False`` means we hold no attribution. It does NOT mean clean, and
    every rendering of "not found" here says so in the payload itself. A client
    that ignores the field still cannot avoid the sentence.
"""

from __future__ import annotations

import logging
from typing import Any

from rugbrain.entity_identity import EntityIdentity, entity_counts, resolve_identity

log = logging.getLogger("rugbrain.entity_service")

#: Stated once. Every consumer cites this rather than inventing its own wording.
REGISTRY_PROVENANCE = (
    "label registry — read-only projection; the registry is owned and written "
    "by its own service, never by this one"
)

#: The sentence a consumer must not be able to drop. Kept as a constant so a
#: test can assert both surfaces carry it verbatim.
UNSEEN_NOTICE = (
    "Address is not in the registry. This is NOT a clean verdict — "
    "the fleet holds no attribution for it."
)


def lookup(address: str, chain: str | None = None) -> EntityIdentity:
    """Resolve one address. Thin, but it is the seam a cache or ACL would wrap."""
    return resolve_identity(address, chain=chain)


def identity_payload(address: str, chain: str | None = None) -> dict[str, Any]:
    """The full identity body, or the honest not-found body. For API + MCP alike."""
    cleaned = (address or "").strip()
    identity = lookup(cleaned, chain=chain)
    if not identity.found:
        return {
            "address": cleaned,
            "found": False,
            "message": UNSEEN_NOTICE,
            "registry": REGISTRY_PROVENANCE,
        }
    body = identity.to_dict()
    body["summary"] = identity.summary()
    body["registry"] = REGISTRY_PROVENANCE
    return body


def merge_into(
    base: dict[str, Any] | None, address: str, chain: str | None = None
) -> dict[str, Any]:
    """Attach identity to an existing result dict without claiming a verdict.

    Used by the MCP tool, where the Qdrant profile is the primary answer and the
    registry is additive. ``found`` is promoted only when the registry actually
    holds the address — never overwritten with False, because a primary layer
    that found something must not be erased by a layer that did not.
    """
    out = dict(base) if isinstance(base, dict) else {}
    try:
        body = identity_payload(address, chain)
    except Exception as exc:
        log.warning("entity_merge_degraded: %s", str(exc)[:160])
        return out
    out["entity"] = body
    out["entity_summary"] = body.get("summary") or body.get("message", "")
    if body.get("found"):
        out["found"] = True
    return out


def summary_payload() -> dict[str, Any]:
    """Registry composition — what we cover, by entity type and in total."""
    counts = entity_counts()
    return {
        "total_rows": sum(counts.values()),
        "by_entity_type": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
        "registry": REGISTRY_PROVENANCE,
        "note": (
            "Row counts are post-dedupe (ReplacingMergeTree FINAL) and span every "
            "chain and source the scanner imports. A count of 0 for a type means we "
            "hold no attribution of that kind, not that none exists."
        ),
    }


__all__ = [
    "REGISTRY_PROVENANCE",
    "UNSEEN_NOTICE",
    "identity_payload",
    "lookup",
    "merge_into",
    "summary_payload",
]
