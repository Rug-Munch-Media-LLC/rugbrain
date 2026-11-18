"""Chain-id resolution for the identity build — config is the only name source.

``config/chains.json`` is the repo's single chain registry (canonical names,
aliases, CAIP-2 ids). CoinGecko supplies only ``asset_platforms[].chain_identifier``,
so the two are joined on the numeric id and never on a guessed name.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

DEFAULT_CHAINS = Path(__file__).resolve().parents[3] / "config" / "chains.json"


def chain_doc(explicit: Mapping[str, Any] | None) -> Mapping[str, Any]:
    """Return the explicit registry document, or read ``config/chains.json``."""
    if explicit is not None:
        return explicit
    loaded: dict[str, Any] = json.loads(DEFAULT_CHAINS.read_text(encoding="utf-8"))
    return loaded


def alias_index(doc: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """Map every canonical name and alias (lowercased) to its config row."""
    index: dict[str, Mapping[str, Any]] = {}
    for chain in doc.get("chains") or ():
        row: Mapping[str, Any] = chain
        index[str(row.get("name", "")).lower()] = row
        for alias in row.get("aliases") or ():
            index[str(alias).lower()] = row
    return index


def chain_id_of(platform: Mapping[str, Any]) -> int | None:
    """Return the integer ``chain_identifier``, or None when it is absent."""
    cid = platform.get("chain_identifier")
    return None if isinstance(cid, bool) or not isinstance(cid, int) else cid


def canonical_ids(doc: Mapping[str, Any]) -> dict[int, str]:
    """``eip155:<id>`` from the config -> canonical chain name."""
    out: dict[int, str] = {}
    for chain in doc.get("chains") or ():
        caip2 = str(chain.get("caip2", ""))
        if caip2.startswith("eip155:"):
            out[int(caip2.split(":", 1)[1])] = str(chain.get("name"))
    return out


def chain_label(
    platform_id: str,
    chain_id: int,
    aliases: Mapping[str, Mapping[str, Any]],
    canonical: Mapping[int, str],
) -> str:
    """Name a chain: config alias first, then the ``eip155`` id, then the platform slug."""
    declared = aliases.get(platform_id.lower())
    if declared is not None:
        return str(declared.get("name"))
    return canonical.get(chain_id, platform_id)


__all__ = [
    "DEFAULT_CHAINS",
    "alias_index",
    "canonical_ids",
    "chain_doc",
    "chain_id_of",
    "chain_label",
]
