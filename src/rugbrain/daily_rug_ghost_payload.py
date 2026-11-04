"""SPDX-License-Identifier: MIT

Copyright (c) 2026 Rug Munch Media LLC

Ghost post payload for one Daily Rug edition.

Pure functions: a story record in, the exact ``posts[0]`` body Ghost's Admin
API accepts out. Nothing here talks to the network, so the payload is
assertable in a test without a Ghost instance.

Shape (fixed by the publication contract):

* ``title``            — exactly the story title, never rewritten or truncated.
* ``custom_excerpt``   — the short teaser (the story dek).
* ``html``             — 2-4 original paragraphs plus the citation table.
* ``canonical_url``    — ``https://rugmunch.io/story/<slug>`` from the story.
* ``feature_image``    — with alt text and a credit caption.
* ``tags``             — the Daily Rug tag set.
* ``status``           — ``draft`` or ``published``, chosen by the caller.
"""

from __future__ import annotations

import html
from typing import Any

MIN_PARAGRAPHS = 2
MAX_PARAGRAPHS = 4
TAGS: tuple[str, ...] = ("daily-rug", "market-intel", "crypto-briefing")
DEFAULT_CREDIT = "Rug Munch Media LLC"


class PayloadError(ValueError):
    """The story cannot be rendered as a Ghost post (contract breach)."""


def _text(value: Any) -> str:
    """Collapse whitespace; the style gate already bounded every field length."""
    return " ".join(str(value or "").split())


def teaser(story: dict[str, Any]) -> str:
    """Short teaser — the story dek."""
    return _text(story.get("dek"))


def paragraphs(story: dict[str, Any], limit: int = MAX_PARAGRAPHS) -> list[dict[str, str]]:
    """The 2-4 body paragraphs, taken in order from the story sections."""
    sections = [s for s in (story.get("sections") or []) if _text(s.get("body"))]
    if len(sections) < MIN_PARAGRAPHS:
        raise PayloadError(f"need at least {MIN_PARAGRAPHS} paragraphs, story has {len(sections)}")
    keep = max(MIN_PARAGRAPHS, min(int(limit), MAX_PARAGRAPHS))
    return [{"heading": _text(s.get("heading")), "body": _text(s["body"])} for s in sections[:keep]]


def canonical_url(story: dict[str, Any]) -> str:
    """The public permalink the Telegram post and the Ghost canonical point at."""
    url = _text(story.get("url"))
    if not url.startswith("https://"):
        raise PayloadError(f"story url must be absolute https, got {url!r}")
    return url


def to_html(story: dict[str, Any], limit: int = MAX_PARAGRAPHS) -> str:
    """Teaser, 2-4 paragraphs, citation table, canonical link, disclaimer."""
    parts = [f"<p><em>{html.escape(teaser(story))}</em></p>"]
    for para in paragraphs(story, limit):
        if para["heading"]:
            parts.append(f"<h2>{html.escape(para['heading'])}</h2>")
        parts.append(f"<p>{html.escape(para['body'])}</p>")
    sources = [s for s in (story.get("sources") or []) if _text(s.get("url"))]
    if sources:
        items = "".join(
            "<li>"
            f'<a href="{html.escape(_text(s["url"]))}">{html.escape(_text(s.get("title")))}</a>'
            f" &mdash; {html.escape(_text(s.get('publisher')))}"
            "</li>"
            for s in sources
        )
        parts.append(f"<h2>Sources</h2><ul>{items}</ul>")
    parts.append(f'<p><a href="{html.escape(canonical_url(story))}">Read the full brief</a></p>')
    disclaimer = _text(story.get("disclaimer"))
    if disclaimer:
        parts.append(f"<p><small>{html.escape(disclaimer)}</small></p>")
    return "".join(parts)


def feature_image(story: dict[str, Any], style: dict[str, Any] | None) -> dict[str, str]:
    """Feature image plus the alt text and credit Ghost renders under it."""
    og = (style or {}).get("open_graph") or {}
    graph = story.get("open_graph") or {}
    image = _text(graph.get("og:image") or og.get("image"))
    if not image:
        return {}
    alt = _text(graph.get("og:image:alt") or og.get("image_alt")) or _text(story.get("title"))
    credit = _text(og.get("image_credit")) or DEFAULT_CREDIT
    return {
        "feature_image": image,
        "feature_image_alt": alt,
        "feature_image_caption": credit,
    }


def build_post(
    story: dict[str, Any],
    *,
    style: dict[str, Any] | None = None,
    status: str = "draft",
    limit: int = MAX_PARAGRAPHS,
) -> dict[str, Any]:
    """One Ghost post payload, keyed by the canonical slug."""
    if status not in {"draft", "published", "scheduled"}:
        raise PayloadError(f"unsupported status {status!r}")
    title = _text(story.get("title"))
    slug = _text(story.get("slug"))
    if not title or not slug:
        raise PayloadError("story needs both a title and a slug")
    post: dict[str, Any] = {
        "title": title,
        "slug": slug,
        "html": to_html(story, limit),
        "custom_excerpt": teaser(story),
        "status": status,
        "canonical_url": canonical_url(story),
        "tags": [{"name": t} for t in TAGS],
    }
    post.update(feature_image(story, style))
    return post
