"""HTTP surface for the entity registry — the customer-facing read path.

WHY A ROUTE AND NOT JUST AN MCP TOOL
    ``rugbrain_wallet_profile`` is for agents inside the fleet. A customer API
    needs the same answer without an LLM in the loop: a plain, cacheable,
    documented JSON response for one address, plus the registry's own
    composition so a client can see what we cover before calling.

    Both read ``rugbrain.entity_service``, which reads the deployment-configured
    label registry (owned by its own service). This module is a view over that,
    never a second store. No business logic
    lives here — the "unseen is not clean" rule and the payload shape are in
    ``rugbrain.entity_service``, so the MCP tool and this route cannot drift.

CONTRACT
    GET /api/v1/entity/registry/summary   -> counts per entity_type + totals
    GET /api/v1/entity/{address}?chain=   -> one identity (404 when never seen)

    ``found=false`` / 404 means UNSEEN, not clean.

CACHING
    300 s. An attribution changes when a label source is re-imported (hours to
    days), not per request, and the read is a ClickHouse key-prefix scan. The
    TTL protects the warehouse from a hot client loop without serving a stale
    verdict to a fraud decision.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse

from rugbrain.entity_service import (
    identity_payload,
    summary_payload,
)

log = logging.getLogger("rugbrain.routes.entity")

router = APIRouter(prefix="/api/v1/entity", tags=["entity"])

CACHE_SECONDS = 300


#: Header-safe provenance. HTTP header values are latin-1, so the em dash that
#: reads well in a JSON body raises UnicodeEncodeError as a header (measured in
#: the route test). ASCII only here; the full sentence stays in the body.
#: ASCII only: header values are latin-1, and an em dash here raised
#: UnicodeEncodeError in the route test. Says what it is without naming the
#: registry's internals - those are a deployment fact.
HEADER_PROVENANCE = "label-registry (read-only projection)"


def _headers() -> dict[str, str]:
    return {
        "Cache-Control": f"public, max-age={CACHE_SECONDS}",
        "X-Entity-Provenance": HEADER_PROVENANCE,
    }


@router.get("/registry/summary")
def registry_summary() -> JSONResponse:
    """What the registry holds, by entity type.

    Declared before ``/{address}`` so the literal path is not swallowed by the
    parameterised one — FastAPI matches in declaration order.
    """
    return JSONResponse(summary_payload(), headers=_headers())


@router.get("/{address}")
def get_entity(
    address: str,
    chain: str | None = Query(default=None, description="Chain filter, e.g. solana, ethereum"),
) -> JSONResponse:
    """One address -> its merged identity across every source that labelled it."""
    cleaned = address.strip()
    if len(cleaned) < 10:
        raise HTTPException(status_code=422, detail="address is too short to be real")
    body = identity_payload(cleaned, chain)
    # 404 is deliberate: an unseen address is not a clean one, and a 200 with
    # found=false gets cached and rendered as "verified" by careless clients.
    status = 200 if body.get("found") else 404
    return JSONResponse(body, status_code=status, headers=_headers())


__all__ = ["router"]
