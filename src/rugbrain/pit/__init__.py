"""Exact point-in-time reads: ``ASOF JOIN`` over immutable parquet, no lookahead.

Replaces the ``WHERE ts <= ? ORDER BY ts DESC LIMIT 1`` idiom with one relational
step that states the as-of semantics instead of relying on sort order.

Two clocks, both needed for a real point-in-time answer:

* **event time** (``ts``) — when the value was true.
* **knowledge time** (``_ingested_at``) — when we learned it. Rows learned after
  ``known_at`` are invisible, so a later restatement cannot rewrite yesterday.

Tie-break rule for two rows sharing ``(entity, ts)``:

1. greatest ``_seq`` wins (monotonic per-snapshot write sequence);
2. if ``_seq`` is NULL or equal, greatest ``_ingested_at`` wins;
3. if both are NULL or equal the answer is UNDEFINED and the reader raises
   ``AmbiguousSnapshot`` — physical row order is never used as a tie-break,
   because that is precisely the silent behaviour this module replaces.
"""

from __future__ import annotations

from .asof import ASOF_TIEBREAK, asof_sql
from .duck import AmbiguousSnapshot, AsOfRow, query_as_of
from .prices import PricePoint, historical_price
from .resolver import Resolution, resolve_symbol

__all__ = [
    "ASOF_TIEBREAK",
    "AmbiguousSnapshot",
    "AsOfRow",
    "PricePoint",
    "Resolution",
    "asof_sql",
    "historical_price",
    "query_as_of",
    "resolve_symbol",
]

from .asof import AsOfSpec

__all__ = ["AsOfSpec"]
