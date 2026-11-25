"""The seam between the published package and the private method.

WHAT THIS IS
    The public `rugbrain` package calls the method through these functions. It
    knows the FUNCTION NAMES and the RESULT SHAPE, and nothing about how they
    work — no thresholds, no signal vocabulary, no weights.

WHY A SEAM AND NOT AN IMPORT
    The methodology gate's own remedy is: "move the method behind the seam (keep
    it in a private package or service and call it over an interface), then
    publish an example that shows the shape without the weights, thresholds or
    signal vocabulary."

    A direct `from rugbrain_private import confidence_scorer` in public code would
    put the private module path in the public tree and, worse, make an absent
    package a hard crash. The seam resolves lazily and degrades in a way a caller
    can SEE.

DEGRADATION IS EXPLICIT
    When the private package is not installed, each function returns a result
    carrying `available=False` and a reason. It never returns 0.0 or a plausible
    number, because a fabricated score on a scam-detection path is worse than no
    score — someone acts on it.
"""

from __future__ import annotations

import importlib
from typing import Any

#: Populated on first successful import, so the resolver runs once.
_MODULE: Any = None
_ERROR: str = ""
_TRIED = False


def _method() -> tuple[Any, str]:
    """(module, reason). ``module`` is None when the private method is absent."""
    global _MODULE, _ERROR, _TRIED
    if _MODULE is not None or _TRIED:
        return _MODULE, _ERROR
    _TRIED = True
    try:
        _MODULE = importlib.import_module("rugbrain_private.scoring")
    except ModuleNotFoundError:
        _ERROR = (
            "rugbrain_private is not installed: the detection method is private "
            "and this deployment has only the open-core surface"
        )
        _MODULE = None
    except Exception as exc:
        _ERROR = f"rugbrain_private failed to import: {type(exc).__name__}: {exc}"
        _MODULE = None
    return _MODULE, _ERROR


def available() -> bool:
    """True when the private method is importable."""
    mod, _ = _method()
    return mod is not None


def reason() -> str:
    """Why the method is unavailable, or "" when it is present."""
    mod, err = _method()
    return "" if mod is not None else err


def confidence(signals: dict[str, Any]) -> dict[str, Any]:
    """Score a signal set. Result shape is stable; the weights are private.

    Returns ``{"available": bool, "score": float | None, "band": str | None,
    "reason": str}``. When the method is absent, ``score`` is None — never 0.0.
    """
    mod, why = _method()
    if mod is None:
        return {"available": False, "score": None, "band": None, "reason": why}
    return mod.confidence(signals)  # type: ignore[no-any-return]


def risk_band(score: float) -> str:
    """Map a score to its band name. Thresholds live in the private package."""
    mod, _ = _method()
    if mod is None:
        return "unknown"
    return mod.risk_band(score)  # type: ignore[no-any-return]


__all__ = ["available", "confidence", "reason", "risk_band"]
