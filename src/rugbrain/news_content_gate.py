"""Content-quality gate: is this extracted text an article, or page chrome?

Measured 2026-10-29 on the served news collections (``rugbrain_news``,
limit=50 → 24 rows): ~5/24 rows were scraped page chrome, not news —
``@font-face {font-family:'Archivo'...}``, ``404: Not found svg>path]…``,
a Decrypt nav plus price ticker, ``section#section-mvtsfl``. The read-side
gate (``result_quality.is_publishable_news``) missed them because it only
looks for ``<html``/``<style``/``<script`` and a 200-char floor: a CSS block
pasted without its tags is 100% "alnum + space", so it passed.

This gate runs BEFORE the row is embedded, so chrome never becomes a vector,
and it is reused on the read path so the two can never disagree.

Five signals, each measured against the live 7-day corpus (4,478 rows) so the
thresholds have a stated margin:

========================  ============  ==========================
signal                    threshold     corpus evidence
========================  ============  ==========================
chrome marker substrings  exact match   only CSS/DOM dumps carry them
prose chars (tags out)    >= 120         chrome fragments 40-400 raw,
                                        real terse briefs 145-168 prose
``{ } ; =`` per 100 chars <= 3.0        prose ~0, stylesheets 5-6
alphabetic-word ratio     >= 0.45       prose median 0.90, ticker 0.53
digit-bearing tokens      <= 0.30       corpus p99 0.163, ticker 0.45
========================  ============  ==========================

Two tests that looked obvious were rejected by measurement:

* a *terminal-punctuation* test rejected real articles whose extractor
  dropped periods (``SEC Clears Tokenized Stocks To Trade Onchain``);
* a *longest-word-run* test rejected every financial brief with numbers in
  it (``Strategy buys 950 Bitcoin for $76M``, run=6). Digit density is the
  signal those rows actually differ on, so that is what is tested.
"""

from __future__ import annotations

import re
from typing import Any, NamedTuple

__all__ = [
    "CODE_MARKERS",
    "MAX_CODE_RATIO",
    "MAX_DIGIT_RATIO",
    "MIN_PLAIN_RATIO",
    "MIN_PROSE_CHARS",
    "ContentVerdict",
    "assess_content",
]

#: Letters/spaces floor, HTML tags removed first.
MIN_PROSE_CHARS = 120

#: Alphabetic words / all tokens. Prose median 0.90; a ticker dump 0.53.
MIN_PLAIN_RATIO = 0.45

#: Tokens carrying a digit / all tokens. Corpus p99 is 0.163.
MAX_DIGIT_RATIO = 0.30

#: ``{ } ; =`` per 100 chars of tag-stripped text.
MAX_CODE_RATIO = 3.0

#: Substrings that only occur in a serialized DOM or CSS payload.
CODE_MARKERS: tuple[str, ...] = (
    "@font-face",
    "@media",
    "font-family:",
    "document.getelementbyid",
    "window.datalayer",
    "__next_data__",
    "svg>path",
    "section#",
    "404: not found",
    "skip to content",
    "cookie-consent",
    "visibility: hidden",
    "var(--",
    "-webkit-",
    "{font-family",
)

_TAG = re.compile(r"<[^>]{1,200}>")
_CODE_CHARS = re.compile(r"[{};=]")
#: Peeled before the plain-word test. ``$``/``%``/digits are deliberately NOT
#: peeled — a ticker token must not count as a word.
_EDGE = " \t\n.,;:!?\"'“”‘’()[]{}<>*#-_/|"  # noqa: RUF001 — Unicode quotes are the point


class ContentVerdict(NamedTuple):
    """Outcome of :func:`assess_content` with the numbers behind it."""

    ok: bool
    reason: str
    chars: int
    prose_chars: int
    plain_ratio: float
    digit_ratio: float
    code_ratio: float

    def as_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "reason": self.reason,
            "chars": self.chars,
            "prose_chars": self.prose_chars,
            "plain_ratio": self.plain_ratio,
            "digit_ratio": self.digit_ratio,
            "code_ratio": self.code_ratio,
        }


def _plain_word(token: str) -> bool:
    """True for an alphabetic word (``Bitcoin``, ``don't``), False for ``$1.2``."""
    peeled = token.strip(_EDGE)
    return (
        len(peeled) >= 2
        and peeled.replace("'", "").replace("’", "").isalpha()  # noqa: RUF001
    )


def _ratios(tokens: list[str]) -> tuple[float, float]:
    """(alphabetic-word ratio, digit-bearing-token ratio)."""
    if not tokens:
        return 0.0, 0.0
    plain = sum(1 for tok in tokens if _plain_word(tok))
    digits = sum(1 for tok in tokens if any(ch.isdigit() for ch in tok))
    return round(plain / len(tokens), 3), round(digits / len(tokens), 3)


def _code_ratio(text: str) -> float:
    """``{ } ; =`` per 100 chars of tag-stripped text (prose ≈ 0)."""
    if not text:
        return 0.0
    return round(100.0 * len(_CODE_CHARS.findall(text)) / len(text), 2)


def _marker_hit(text: str) -> str:
    """First serialized-DOM/CSS marker in *text*, or ``""``."""
    lowered = text.lower()
    for marker in CODE_MARKERS:
        if marker in lowered:
            return marker
    return ""


def _judge(verdict: Any, tokens: list[str], prose: int, code_ratio: float) -> ContentVerdict:
    """Ordered checks; the first failure names the reason.

    Split from :func:`assess_content` to keep each function's branching under
    the complexity ceiling — the ORDER matters (a chrome marker is a stronger
    signal than a low prose count) and reads better as one list.
    """
    if not tokens:
        return verdict(False, "empty")
    if prose < MIN_PROSE_CHARS:
        return verdict(False, "under_prose_floor")
    if code_ratio > MAX_CODE_RATIO:
        return verdict(False, "code_density")
    plain_ratio, digit_ratio = _ratios(tokens)
    if plain_ratio < MIN_PLAIN_RATIO:
        return verdict(False, "not_prose:word_ratio")
    if digit_ratio > MAX_DIGIT_RATIO:
        return verdict(False, "table_dump:digit_ratio")
    return verdict(True, "ok")


def assess_content(text: str, *, source: str = "") -> ContentVerdict:
    """Judge one extracted document. ``ok=False`` means do not embed it.

    ``source`` is accepted for call-site symmetry and future per-source
    thresholds; it does not change the verdict today.
    """
    del source
    stripped = _TAG.sub(" ", " ".join(str(text or "").split()))
    tokens = stripped.split()
    plain_ratio, digit_ratio = _ratios(tokens)
    code_ratio = _code_ratio(stripped)

    def verdict(ok: bool, reason: str) -> ContentVerdict:
        return ContentVerdict(
            ok, reason, len(stripped), sum(1 for ch in stripped if ch.isalpha() or ch.isspace()),
            plain_ratio, digit_ratio, code_ratio,
        )

    marker = _marker_hit(stripped)
    if marker:
        return verdict(False, f"chrome_marker:{marker}")
    prose = sum(1 for ch in stripped if ch.isalpha() or ch.isspace())
    return _judge(verdict, tokens, prose, code_ratio)
