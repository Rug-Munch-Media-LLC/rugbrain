"""Axis registry, weights, and shared numeric helpers for news rating."""

from __future__ import annotations

# Re-exported: news_rating/__init__ imports AXIS_WEIGHTS from here, so it is
# part of this module's public surface even though axes.py does not use it.
from rugbrain_private.thresholds import WEIGHTS_NEWS_AXIS as AXIS_WEIGHTS  # noqa: F401

# ── Axis registry ───────────────────────────────────────────────────────
AXES: tuple[str, ...] = (
    "source_credibility",
    "factual_density",
    "timeliness",
    "bias",
    "corroboration",
    "technical_depth",
    "source_diversity",
)

# Weights are PRIVATE (open-core boundary, 2026-11-25): the blend is
# the product. Imported by name so the public tree shows the shape.

# Legacy factuality/source-reputation thresholds (bridge to ratings.py).
FACTUALITY_VERIFIED_MIN = 75
FACTUALITY_REPORTED_MIN = 50
REPUTATION_ESTABLISHED_MIN = 75
REPUTATION_INDEPENDENT_MIN = 50


def _clamp(value: float, low: int = 0, high: int = 100) -> int:
    return int(max(low, min(high, round(value))))
