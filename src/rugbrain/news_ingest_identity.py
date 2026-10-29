"""Ingest-side gate + event identity for the news write path.

Two decisions the write path must make before a point exists, kept out of
``scripts/news_to_rag.py`` (a 690-line script that is shrink-only):

1. **Is this row an article, or page chrome?** :func:`gate_reason` returns the
   exclusion reason (or ``""``). Called before any embed, so chrome never
   becomes a vector.
2. **Which event is it?** :class:`EventResolver` mints a deterministic
   ``event_id`` and, when the in-run near-duplicate window matches a vector
   already seen, INHERITS that row's id. The copy is still stored — a second
   publisher of the same story is a second SOURCE, not a duplicate — which is
   what lets retrieval return one row with N sources.
"""

from __future__ import annotations

import os
from typing import Any

from rugbrain.near_dup import NearDuplicateIndex
from rugbrain.news_content_gate import assess_content
from rugbrain.news_event_id import event_id_for

__all__ = ["CHROME_REASON_PREFIX", "EventResolver", "gate_reason"]

CHROME_REASON_PREFIX = "content_gate:"

#: In-run window. 0.88 sits in the 0.85-0.88 band the recall stage uses; 0.92
#: was tuned for same-hour rewrites and misses a republish hours later.
DEFAULT_THRESHOLD = float(os.getenv("NEWS_NEAR_DUP_THRESHOLD", "0.88"))


def gate_reason(title: Any, summary: Any, body: Any) -> str:
    """``""`` when the row is publishable, else the exclusion reason.

    The reason is stored on the ``news_items`` row, so a rejected article is
    visible to an operator instead of silently missing.
    """
    text = "\n".join(str(part) for part in (title, summary, body) if part)
    verdict = assess_content(text)
    return "" if verdict.ok else f"{CHROME_REASON_PREFIX}{verdict.reason}"


class EventResolver:
    """Mint or inherit an ``event_id`` per news row for one ingest run."""

    def __init__(self, threshold: float = DEFAULT_THRESHOLD, window: int = 8192) -> None:
        self._index = NearDuplicateIndex(
            embedder=None, threshold=threshold, window=window, ttl_s=6 * 3600.0
        )
        self._events: dict[str, str] = {}
        self.hits = 0

    def resolve(
        self, news_id: str, title: Any, summary: Any, first_vector: list[float] | None
    ) -> str:
        """Return the event id for this row, inheriting a match when found."""
        event = event_id_for(str(title or ""), str(summary or ""))
        if first_vector:
            is_dup, _sim, matched = self._index.check_and_add_vector(news_id, first_vector)
            if is_dup:
                self.hits += 1
                event = self._events.get(matched, event)
        self._events[news_id] = event
        return event

    def stats(self) -> dict[str, Any]:
        return {"near_dup_hits": self.hits, "events": len(set(self._events.values()))}
