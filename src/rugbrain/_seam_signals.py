"""Resolve the private signal vocabularies, or None on the open-core surface.

WHY ONE MODULE
    Seven public modules need the same three things: the private vocabulary if it
    is installed, a `None` that a caller can SEE, and no import error when it is
    not. Repeating that try/except in each of them put the same fallback in seven
    places, so a change to the degradation rule had seven homes and the oversized
    files grew a line each time. Here it has one.

WHY None AND NOT AN EMPTY TUPLE
    An empty vocabulary is a detection pipeline that silently matches nothing —
    the failure looks like "no scams today", not "the method is missing". Callers
    that depend on a vocabulary must check for None and say so; see
    `rugbrain.scam_watch.models.SIGNAL_CODES_AVAILABLE` for that pattern.
"""

from __future__ import annotations

from typing import Any

try:
    from rugbrain_private import signals as signals
except ModuleNotFoundError:  # open-core surface only: the method is not installed
    signals = None  # type: ignore[assignment]

__all__ = ["signals"]


def vocabulary(name: str) -> tuple[str, ...]:
    """One private vocabulary, or a loud error — never an empty stand-in."""
    if signals is None:
        raise RuntimeError(
            f"rugbrain_private is not installed; the `{name}` vocabulary is private "
            "and this deployment has only the open-core surface"
        )
    return tuple(getattr(signals, name))  # type: ignore[no-any-return]


def available() -> bool:
    """True when the private vocabularies are importable."""
    return signals is not None


__all__ += ["available", "vocabulary"]

#: Kept for callers that annotate their own module-level name.
_Any: Any = None
