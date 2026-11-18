"""Read-only Qdrant helpers for the news audit/backfill scripts.

Four scripts (audit, recall probe, feed proof, event backfill) each need the
same three things: scroll a collection's payloads, fetch the stored vectors
for a bounded id list, and read a point as ``(title, lede)``. Carrying a copy
in each script meant four places to fix a named-vector quirk; this module is
the single one.

Nothing here writes. The only exceptions are raised by the caller.
"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any

__all__ = ["QDRANT", "doc_text", "post", "scroll", "title_lede", "vector_name", "vectors"]

QDRANT = os.getenv("QDRANT_URL", "http://127.0.0.1:6334")


def _request(url: str, body: dict[str, Any] | None) -> dict[str, Any]:
    """One loopback Qdrant call. ``body=None`` means GET."""
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(  # noqa: S310 — loopback URL from env
        url, data=data, headers={"Content-Type": "application/json"}
    )
    # nosec B310 — the URL is a loopback Qdrant endpoint read from config, never
    # user input. `# noqa` covers ruff's rule name; bandit needs its own marker
    # on the same line, or it reports a Medium the security job blocks on.
    with urllib.request.urlopen(req, timeout=180) as resp:  # nosec B310  # noqa: S310
        return json.load(resp)


def post(path: str, body: dict[str, Any]) -> dict[str, Any]:
    """POST *body* to ``QDRANT + path`` and return the decoded JSON."""
    return _request(f"{QDRANT}{path}", body)


def get(path: str) -> dict[str, Any]:
    """GET ``QDRANT + path``."""
    return _request(f"{QDRANT}{path}", None)


def scroll(collection: str) -> list[dict[str, Any]]:
    """Every point of *collection*, payload only, tagged with ``_col``."""
    out: list[dict[str, Any]] = []
    offset: Any = None
    while True:
        body: dict[str, Any] = {"limit": 500, "with_payload": True, "with_vector": False}
        if offset is not None:
            body["offset"] = offset
        result = post(f"/collections/{collection}/points/scroll", body)["result"]
        for point in result["points"]:
            point["_col"] = collection
            out.append(point)
        offset = result.get("next_page_offset")
        if not result["points"] or offset is None:
            return out


def vectors(collection: str, ids: list[str]) -> dict[str, list[float]]:
    """Stored dense vectors for *ids* — candidates only, never the whole lane.

    Reading the vector instead of re-embedding is what makes the confirm stage
    free: the corpus-lane embed call is the expensive part of this pipeline.
    """
    got: dict[str, list[float]] = {}
    for start in range(0, len(ids), 64):
        result = post(
            f"/collections/{collection}/points",
            {"ids": ids[start : start + 64], "with_vector": True, "with_payload": False},
        )
        for point in result.get("result") or []:
            vec = point.get("vector")
            if isinstance(vec, dict):
                vec = vec.get("dense")
            if isinstance(vec, list):
                got[str(point["id"])] = vec
    return got


def vector_name(collection: str) -> str:
    """Named dense vector name, or ``""`` for a legacy bare-vector collection.

    ``podcast_episodes``/``newsletters`` declare ``dense``; ``news_articles_8b``
    is unnamed. Sending ``using: dense`` to the latter is HTTP 400
    "Not existing vector name", so the name is read, never assumed.
    """
    params = get(f"/collections/{collection}")["result"]["config"]["params"]
    declared = params.get("vectors")
    if isinstance(declared, dict) and "dense" in declared:
        return "dense"
    return ""


def doc_text(point: dict[str, Any]) -> str:
    """Everything a reader would see — what the content gate judges."""
    payload = point.get("payload") or {}
    meta = payload.get("metadata") or {}
    parts = [meta.get("title"), meta.get("description"), meta.get("summary")]
    parts.append(payload.get("content"))
    return " ".join(str(p) for p in parts if p)


def title_lede(point: dict[str, Any]) -> tuple[str, str]:
    """(title, lede) used for dedupe identity — never the body."""
    payload = point.get("payload") or {}
    meta = payload.get("metadata") or {}
    content = str(payload.get("content") or "")
    title = str(meta.get("title") or content[:120])
    lede = str(meta.get("summary") or meta.get("description") or content[:400])
    return title, lede
