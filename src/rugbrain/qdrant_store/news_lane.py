"""Resolve the legacy ``news_v2`` logical name to its canonical lane twin.

``news_v2`` is a LOGICAL name, not a storage target: writes must land on
``news_v2_8b`` (4096-d). Writing the unresolved base name left a 24-point
shell that the story updater re-upserted forever at ~7/min — the same defect
fixed for ``news_articles`` in ``news_realtime.py``. Resolution is call-time
(the env may change) and idempotent (an ``_8b`` name passes through).
"""

from __future__ import annotations

import os

from rugbrain.qdrant_store.lane_resolver import resolve_collection

#: Legacy logical name, kept so an existing NEWS_V2_COLLECTION override still works.
NEWS_LOGICAL_COLLECTION = "news_v2"


def news_collection() -> str:
    """Return the collection news-story writes must target (never the legacy base)."""
    configured = os.getenv("NEWS_V2_COLLECTION", NEWS_LOGICAL_COLLECTION)
    return resolve_collection(configured) or NEWS_LOGICAL_COLLECTION
