"""Writer lane — 3 free providers, 3 vendors, automatic fallback.

WHY (2026-11-21): the content pipeline's prose quality was capped by whichever
single model happened to be configured. A single lane is a single point of
failure AND a single voice: when it was down the channel silently fell back to
a deterministic template, and when it answered the style never varied.

Policy (operator, 2026-11-21): **free, reliable, no single vendor.** Each rung
is a different provider, so one vendor's outage, quota or deprecation cannot
silence the channel. Every rung is a 100B+-class instruct model, not a small
model dressed up as a writer.

Order is cheapest-capable-first with the strongest prose last:
  1. `siliconflow/zai-org/GLM-5.3-Flash`  — hosted 8B-class, fast
  2. `darkbloom/glm-5.3-flash`            — independent darkbloom route
  3. `darkbloom/gpt-oss-20b`              — second darkbloom model, different family

Every attempt is recorded. If all three fail, `write_story` returns None and the
caller's deterministic renderer runs — never a blank post, never a silent swap.
"""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

logger = logging.getLogger("rugbrain.content")

#: Gateway + credential. LiteLLM is the only egress; one key, every provider.
GATEWAY = os.getenv("RAG_WRITER_URL", "http://127.0.0.1:4000/v1/chat/completions")
GATEWAY_KEY_FILE = os.getenv("RAG_WRITER_KEY_FILE", "/srv/secrets/litellm_master_key")

#: (model, human label) — one per provider, strongest last.
WRITER_LANES: tuple[tuple[str, str], ...] = (
    ("siliconflow/zai-org/GLM-5.3-Flash", "siliconflow-glm"),
    ("darkbloom/glm-5.3-flash", "darkbloom-glm"),
    ("darkbloom/gpt-oss-20b", "darkbloom-oss"),
)

TIMEOUT = float(os.getenv("RAG_WRITER_TIMEOUT", "90"))
#: Reasoning models spend the first N tokens on hidden reasoning. Measured on
#: GLM-5.3-Flash: 580 reasoning tokens for a 3-sentence bulletin at 1400 budget
#: → `finish_reason=length` with EMPTY content, which reads as "lane down".
#: 6000 leaves ample headroom for both reasoning and prose.
MAX_TOKENS = int(os.getenv("RAG_WRITER_MAX_TOKENS", "6000"))
TEMPERATURE = float(os.getenv("RAG_WRITER_TEMPERATURE", "0.5"))


class WriterUnavailable(Exception):
    """Every lane failed; the caller must use the deterministic renderer."""


def _key() -> str:
    """Read the gateway key from the file, then the environment."""
    try:
        with open(GATEWAY_KEY_FILE, encoding="utf-8") as fh:
            key = fh.read().strip()
        if key:
            return key
    except OSError:
        pass
    return os.getenv("LITELLM_MASTER_KEY", "")


def _strip_think(text: str) -> str:
    """Drop a leading `<think>...</think>` block some open models emit."""
    if "</think>" in text:
        text = text.split("</think>", 1)[1]
    return text.strip()


async def _call(client: httpx.AsyncClient, model: str, system: str, notes: str) -> str | None:
    """One completion attempt. None on any failure — the caller falls through."""
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": notes[:9000]},
        ],
        "temperature": TEMPERATURE,
        "max_tokens": MAX_TOKENS,
    }
    try:
        resp = await client.post(
            GATEWAY,
            headers={
                "Authorization": f"Bearer {_key()}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
    except httpx.HTTPError as exc:
        logger.warning("writer_lane_unreachable lane=%s err=%s", model, str(exc)[:90])
        return None
    if resp.status_code != 200:
        logger.warning("writer_lane_rejected lane=%s status=%s", model, resp.status_code)
        return None
    try:
        choices = resp.json().get("choices") or []
    except ValueError:
        return None
    if not choices:
        return None
    text = _strip_think(str((choices[0].get("message") or {}).get("content") or ""))
    return text or None


async def write_story(
    story: dict[str, Any],
    *,
    system: str,
    notes: str | None = None,
    lanes: tuple[tuple[str, str], ...] | None = None,
) -> dict[str, Any]:
    """Write one story through the first lane that answers.

    Returns ``{"text", "lane", "attempts"}``. Raises :class:`WriterUnavailable`
    when every lane failed, so the caller can fall back loudly instead of
    publishing a template as if it were written.
    """
    body = notes if notes is not None else _story_notes(story)
    attempts: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        for model, label in lanes or WRITER_LANES:
            text = await _call(client, model, system, body)
            attempts.append({"lane": label, "ok": bool(text)})
            if text:
                logger.info("writer_lane_used lane=%s chars=%d", label, len(text))
                return {"text": text, "lane": label, "attempts": attempts}
    raise WriterUnavailable(
        f"all {len(attempts)} writer lanes failed: {[a['lane'] for a in attempts]}"
    )


def _meta_facts(story: dict[str, Any]) -> str:
    """The metadata block, or ``""`` when there is nothing worth listing."""
    meta = story.get("metadata") or {}
    if not isinstance(meta, dict) or not meta:
        return ""
    facts = ", ".join(f"{k}={v}" for k, v in list(meta.items())[:8])
    return f"Metadata: {facts}" if facts else ""


def _story_notes(story: dict[str, Any]) -> str:
    """Flatten a story into the notes block the writer sees."""
    source = story.get("source") or story.get("url") or ""
    body = str(story.get("content") or "").strip()
    parts = [
        f"Title: {story.get('title') or ''}",
        f"Category: {story.get('category') or ''}",
        f"Source: {source}",
        f"Published: {story.get('ts') or ''}",
    ]
    if body:
        parts.append(f"Facts:\n{body}")
    facts = _meta_facts(story)
    if facts:
        parts.append(facts)
    return "\n\n".join(parts)


__all__ = ["WRITER_LANES", "WriterUnavailable", "write_story"]
