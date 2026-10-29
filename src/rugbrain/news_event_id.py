"""Event identity: one id per story, so retrieval returns N sources not N copies.

The feed currently returns the same story several times — measured 2026-10-29:
``rugbrain_news`` limit=50 → 24 rows, two rows sharing the identical title
"Coinbase Launches 15-Minute And Hourly Crypto Price Markets". Retrieval has
no way to know those are one event, because every row's payload identity is
its own ``news_id``.

An ``event_id`` is written into the Qdrant payload at ingest:

* **Deterministic** — :func:`event_id_for` hashes the normalised title token
  SET (order-independent), so the same headline always mints the same id,
  even across a re-ingest, a crash, or a different worker.
* **Inherited on match** — when the MinHash-LSH recall stage
  (``news_dedupe.MinHashLSH``) returns a candidate that cosine confirms at
  0.86, ingest reuses that candidate's ``event_id`` instead of minting a new
  one. That is what clusters a *reworded* republish to the original event.
* **Readable** — ``ev_`` + 16 hex chars, stable and filterable in Qdrant.

Already-ingested rows have no ``event_id``. They are NOT silently skipped:
``scripts/news_event_backfill.py`` recomputes them offline over the stored
payloads and writes them back with ``set_payload`` (payload only — no
re-embed, no delete, no re-upsert), so retrieval's grouping is correct for
history too. Until it runs, retrieval falls back to the title fingerprint
computed on the fly (see ``news_feed_query.resolve_event_id``), which is a
no-op for older points rather than a broken key.
"""

from __future__ import annotations

import hashlib

from rugbrain.news_dedupe import normalize_for_dedupe

__all__ = ["EVENT_PREFIX", "event_id_for", "is_event_id"]

EVENT_PREFIX = "ev_"

#: Tokens kept for the fingerprint. Enough for a headline, short enough that
#: a trailing clause added by one publisher does not fork the event.
_FP_TOKENS = 14


def _fingerprint(title: str, lede: str = "") -> str:
    """Order-independent token-set fingerprint of a headline + lede."""
    tokens = sorted(set(normalize_for_dedupe(title, lede).split()[:_FP_TOKENS]))
    return " ".join(tokens)


def event_id_for(title: str, lede: str = "") -> str:
    """Deterministic event id from a headline (+ optional lede).

    Two rows with the same content words in a different order share an id;
    a materially different story does not, which is why the token SET is
    used rather than a MinHash signature (signatures are permutation-seeded
    and are not stable across index rebuilds).
    """
    fp = _fingerprint(title, lede)
    if not fp:
        return ""
    digest = hashlib.sha1(fp.encode(), usedforsecurity=False).hexdigest()[:16]
    return f"{EVENT_PREFIX}{digest}"


def is_event_id(value: object) -> bool:
    """True when *value* looks like an id minted by :func:`event_id_for`."""
    if not isinstance(value, str) or not value.startswith(EVENT_PREFIX):
        return False
    return len(value) == len(EVENT_PREFIX) + 16 and all(
        ch in "0123456789abcdef" for ch in value[len(EVENT_PREFIX) :]
    )
