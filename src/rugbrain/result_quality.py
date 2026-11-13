"""Quality gates for returned feed/search items.

Two jobs, both about not shipping noise as if it were content:

1. :func:`is_publishable_news` rejects scraped page chrome. The news collections
   hold raw crawls as well as articles, so a generic query returns nav menus,
   cookie-consent CSS and inline JSON-LD as "news". A caller cannot tell those
   from an article, so the gate runs before anything is returned.
2. :func:`dedupe_by_content` collapses the same story reached through several
   collections. A multi-collection brief that concatenates per-collection
   results repeats itself, and repetition reads as corroboration.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

#: Marker substrings of page chrome, not editorial text.
_CHROME_MARKERS: tuple[str, ...] = (
    "visibility: hidden",
    "w-mod-js",
    "document.documentElement",
    "@context",
    "__NEXT_DATA__",
    "cookie-consent",
    "cookieconsent",
    "window.dataLayer",
    "<html",
    "<script",
    "<style",
)

#: A real article is longer than a nav label. Measured on the live collections:
#: chrome fragments run 40-400 chars, articles 400+.
_MIN_CONTENT_CHARS = 200


def _text_of(item: dict[str, Any]) -> str:
    """The body text of a search row, wherever the caller put it.

    A Qdrant hit carries its fields under ``metadata`` (the payload), not at the
    top level. Reading only ``item["content"]`` therefore returned "" for every
    real row, so ``is_publishable_news`` rejected ALL of them and /feed/all served
    an empty list while the corpus was full — measured 2026-11-13. Both shapes are
    valid callers, so both are read.
    """
    direct = str(item.get("content", "") or "").strip()
    if direct:
        return direct
    meta = item.get("metadata")
    if isinstance(meta, dict):
        return str(meta.get("content", "") or "").strip()
    return ""


def is_publishable_news(item: dict[str, Any]) -> bool:
    """True when *item* reads as editorial content rather than page chrome."""
    content = _text_of(item)
    if len(content) < _MIN_CONTENT_CHARS:
        return False
    lowered = content.lower()
    if any(marker.lower() in lowered for marker in _CHROME_MARKERS):
        return False
    alnum = sum(ch.isalnum() or ch.isspace() for ch in lowered)
    return alnum / len(lowered) >= 0.6


def _content_key(item: dict[str, Any]) -> str:
    """Normalized identity of the story, ignoring source and score noise.

    Uses :func:`_text_of`, so a Qdrant hit (fields under ``metadata``) and a plain
    dict are deduped on the same basis. Reading only the top level keyed every
    metadata-wrapped row to "" — which collapsed ALL of them to one key and left a
    single result, the same defect class as is_publishable_news (2026-11-13).
    """
    content = re.sub(r"\s+", " ", _text_of(item)).strip().lower()
    if not content:
        return ""
    return hashlib.sha256(content[:400].encode()).hexdigest()


def dedupe_by_content(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop repeats, keeping the first (already score-sorted) occurrence."""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        key = _content_key(item)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


__all__ = ["dedupe_by_content", "is_publishable_news"]
