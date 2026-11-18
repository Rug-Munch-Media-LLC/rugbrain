"""Quality gates for returned feed/search items.

Three jobs, all about not shipping noise as if it were content:

1. :func:`is_publishable_news` rejects scraped page chrome. The news
   collections hold raw crawls as well as articles, so a generic query returns
   nav menus, cookie-consent CSS and inline JSON-LD as "news". A caller cannot
   tell those from an article, so the gate runs before anything is returned.
   It DELEGATES to :func:`rugbrain.news_content_gate.assess_content` — the
   ingest gate — so the two can never drift. The local substring list this
   function used to carry missed every chrome class that mattered after the
   extractor dropped the ``<style>`` tags ("@font-face", "section#", ticker
   dumps), which is how 5 of 24 feed rows were chrome on 2026-10-29.
2. :func:`dedupe_by_content` collapses the same story reached through several
   collections when both rows carry identical text.
3. :func:`dedupe_by_event` collapses the same EVENT across days and
   publishers: it groups on the ``event_id`` written at ingest and returns one
   representative per event with every source listed, so N copies of a story
   read as one story with N sources instead of N stories.
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

from rugbrain.news_content_gate import assess_content

logger = logging.getLogger(__name__)

__all__ = ["dedupe_by_content", "dedupe_by_event", "event_id_of", "is_publishable_news"]


def _item_text(item: dict[str, Any]) -> str:
    """The text a reader would see: title + lede/description + content."""
    meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    parts = [meta.get("title"), meta.get("summary"), meta.get("description")]
    parts.append(item.get("content"))
    return " ".join(str(p) for p in parts if p)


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
    return assess_content(_text_of(item)).ok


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


def event_id_of(item: dict[str, Any]) -> str:
    """The event id on the payload, minted on the fly for pre-backfill rows.

    Older points carry no ``event_id``; computing it from the title keeps the
    grouping correct instead of degrading to one-row-per-event. The backfill
    script writes the same value into the payload so retrieval can filter on it.
    """
    from rugbrain.news_event_id import event_id_for

    meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    stamped = meta.get("event_id")
    if isinstance(stamped, str) and stamped:
        return stamped
    title = str(meta.get("title") or "")
    lede = str(meta.get("summary") or meta.get("description") or "")
    if not title:
        title = str(item.get("content") or "")[:120]
    return event_id_for(title, lede) or _content_key(item)


def _rank(item: dict[str, Any]) -> float:
    meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    try:
        return float(meta.get("quality_score") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _collect_events(
    items: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], dict[str, list[str]], dict[str, int], list[str]]:
    """Group rows by event: best row per event, sources, counts, first-seen order."""
    best: dict[str, dict[str, Any]] = {}
    sources: dict[str, list[str]] = {}
    counts: dict[str, int] = {}
    order: list[str] = []
    for item in items:
        event = event_id_of(item)
        meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        label = str(meta.get("source") or meta.get("publisher") or item.get("source") or "")
        counts[event] = counts.get(event, 0) + 1
        bucket = sources.setdefault(event, [])
        if label and label not in bucket:
            bucket.append(label)
        current = best.get(event)
        if current is None:
            best[event] = item
            order.append(event)
        elif _rank(item) > _rank(current):
            best[event] = item
    return best, sources, counts, order


def dedupe_by_event(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per event: the best-quality copy, carrying every source.

    Input order is the ranking order, so ties keep the higher-ranked row. The
    representative gains ``sources`` (deduped source labels) and ``copy_count``
    so a caller can tell corroboration from repetition.
    """
    best, sources, counts, order = _collect_events(items)
    out: list[dict[str, Any]] = []
    for event in order:
        row = best[event]
        row["event_id"] = event
        row["sources"] = sources.get(event, [])
        row["copy_count"] = counts.get(event, 1)
        out.append(row)
    if len(out) != len(items):
        logger.debug("event_dedupe in=%d out=%d", len(items), len(out))
    return out
