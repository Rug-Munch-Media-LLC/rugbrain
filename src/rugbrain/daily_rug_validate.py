"""SPDX-License-Identifier: MIT
Copyright (c) 2026 Rug Munch Media LLC

Publication checks for a Daily Rug brief: schema, citations, numbers, style.

Two of these checks are the anti-hallucination contract. A citation marker
must resolve to a real source id, and a number written by a model writer must
appear in the evidence it was given. Everything else is shape and style.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from rugbrain.content_style import load_style
from rugbrain.content_style_lint import lint_text

REQUIRED_KEYS = (
    "status",
    "slug",
    "url",
    "title",
    "dek",
    "date",
    "sections",
    "sources",
    "tokens",
    "charts",
    "cta",
    "disclaimer",
    "open_graph",
    "telegram",
    "writer",
)
NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
MARKER_RE = re.compile(r"\[(\d{1,2})\]")

#: Non-English number spellings seen in the Telegram firehose. A pt-BR source
#: writes "US$ 6,3 bilhões"; the model reads it as $6.3B and the guard then
#: rejects it as invented, because "6,3" normalised to "63". Measured 2026-11-21:
#: this single mismatch stripped two paragraphs and emptied the edition.
_LOCALE_NUMBERS: tuple[tuple[str, str], ...] = (
    ("bilhões", "b"),
    ("bilhões", "bn"),
    ("milhões", "m"),
    ("mil", "k"),
)


def _normalise_locale(text: str) -> str:
    """Rewrite non-English magnitude words to their English abbreviations."""
    lowered = text.lower()
    for foreign, abbreviation in _LOCALE_NUMBERS:
        lowered = lowered.replace(foreign, abbreviation)
    return lowered


def numbers(text: str) -> set[str]:
    """Normalised numeric tokens, so 1,250 and 1250 compare equal.

    Also handles the pt-BR decimal comma (``6,3`` -> ``6.3``), because a source
    that writes "US$ 6,3 bilhões" is stating six point three billion, and a
    guard that read it as sixty-three rejected a true claim.
    """
    # Substitute magnitude words FIRST: "6,3 bilhões" must read as "6,3 b" so
    # the decimal-comma rule sees a word boundary. Doing it after left "6,3"
    # followed by a letter, which the boundary check rejected.
    normalised = _normalise_locale(text)
    out: set[str] = set()
    for match in NUMBER_RE.finditer(normalised):
        token = match.group(0)
        # A comma followed by 1-2 digits (pt-BR/es: "6,3", "1,73") is a decimal
        # separator; 3 digits is a thousands separator. Without this a Brazilian
        # source's "US$ 6,3 bilhões" became "63" and the guard stripped the true
        # paragraph.
        out.add(re.sub(r",(\d{1,2})(?!\d)", r".\1", token).replace(",", ""))
    return out


def reference_numbers(evidence: Sequence[dict[str, Any]], date: str) -> set[str]:
    """Numbers a writer may use: those in the evidence, plus ids and the date."""
    corpus = " ".join(f"{row['title']} {row['snippet']}" for row in evidence) + " " + date
    allowed = numbers(corpus) | {str(i) for i in range(1, 9)}
    allowed |= set(date.split("-"))
    return allowed


def validate_daily_rug(doc: dict[str, Any], style: dict[str, Any] | None = None) -> list[str]:
    """Schema, citation and style problems that block publication."""
    rules = style or load_style()
    budgets = rules["length_budgets"]
    problems = [f"schema: missing {key}" for key in REQUIRED_KEYS if key not in doc]
    if problems or doc.get("status") not in ("ok", "needs_review"):
        return problems

    sections = doc["sections"]
    minimum, maximum = int(budgets["sections_min"]), int(budgets["sections_max"])
    if not minimum <= len(sections) <= maximum:
        problems.append(f"structure: {len(sections)} sections, need {minimum}-{maximum}")

    source_ids = {row["id"] for row in doc["sources"]}
    for index, section in enumerate(sections):
        text = f"{section['heading']}\n{section['body']}"
        markers = [int(m) for m in MARKER_RE.findall(text)]
        if not markers:
            problems.append(f"citations: section {index} has no [n] marker")
        problems += [
            f"citations: section {index} marker [{m}] unresolved"
            for m in markers
            if m not in source_ids
        ]
        problems += [
            f"style: section {index} {item}"
            for item in lint_text(text, "daily_rug_max", style=rules)
        ]

    if len({row["url"] for row in doc["sources"]}) < int(rules["citations"]["min_sources"]):
        problems.append("citations: fewer than two distinct source URLs")
    if len(doc["title"]) > int(budgets["headline_chars"]):
        problems.append("length: title over headline budget")
    if len(doc["dek"]) > int(budgets["dek_chars"]):
        problems.append("length: dek over budget")
    if not str(doc["disclaimer"]).strip():
        problems.append("disclaimer: missing")
    if not doc["url"].startswith(rules["slug"]["base_url"]):
        problems.append("slug: url is not on the canonical base")
    if doc["telegram"]["chars"] >= int(budgets["telegram_hard_limit"]):
        problems.append("length: telegram summary hits the 4096 hard limit")
    problems += [
        f"style: brief {item}"
        for item in lint_text(doc["body_markdown"], "daily_rug_max", style=rules)
    ]
    return problems
