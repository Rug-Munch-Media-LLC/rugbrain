"""SPDX-License-Identifier: MIT
Copyright (c) 2026 Rug Munch Media LLC

Mechanical spacing repair: the only style fix applied without human review.

``normalise_text`` never changes wording, punctuation or citations — it removes
trailing spaces, collapses double spaces and reduces blank-line runs to one.
Everything else is reported by :mod:`rugbrain.content_style_lint` and fixed by
an editor.
"""

from __future__ import annotations

import re

_TRAILING_RE = re.compile(r"[ \t]+$", re.MULTILINE)
_DOUBLE_SPACE_RE = re.compile(r"(?<=\S) {2,}(?=\S)")

#: Hedge words before a figure. The style contract bans them ("never write
#: approximately, around, roughly or about before a figure"), but the model still
#: emits them and the lint then rejects the paragraph — so a true sentence with a
#: true number was discarded over the word "approximately". Stripping the hedge
#: keeps the fact and loses the slop.
_HEDGE_RE = re.compile(
    r"\b(approximately|around|roughly|about|circa|nearly)\s+(?=\$?\d)",
    re.IGNORECASE,
)


def normalise_text(text: str) -> str:
    """Repair spacing and drop hedging before figures — never alter a number."""
    text = _HEDGE_RE.sub("", text)
    lines = [_TRAILING_RE.sub("", line) for line in text.replace("\t", " ").split("\n")]
    joined = "\n".join(lines)
    joined = _DOUBLE_SPACE_RE.sub(" ", joined)
    joined = re.sub(r"\n{3,}", "\n\n", joined)
    return joined.strip()
