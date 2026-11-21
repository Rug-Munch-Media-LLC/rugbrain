"""Writer lanes — free API models that are GOOD WRITERS BY DESIGN.

WHY (2026-11-21, rewritten): the first version used reasoning models
(gpt-oss-120b, GLM-5.3-Flash) that spent 2,500-7,000 hidden tokens "thinking"
before emitting a word. A 4-paragraph edition either came back EMPTY
(finish_reason=length) or took 90-150s. That is the wrong tool for prose.

The right tool is an instruction-tuned model with reasoning DISABLED — it writes
directly, in 4s, with clean JSON. Measured on the full edition prompt:

  kilocode/nvidia/nemotron-3-ultra-550b-a55b:free + reasoning:off
      -> 4s, 3 paragraphs, status ok, 0 reasoning tokens

We prefer `kilocode` deliberately: it is a LOW-VOLUME provider here (the mandate
is to spread load, not pound the same vendor), and the 550B model writes well.

Ladder (first that answers wins; every rung is free):
  1. kilocode/nvidia/nemotron-3-ultra-550b-a55b:free  — strong writer, 4s
  2. groq/openai/gpt-oss-120b                          — independent vendor
  3. darkbloom/gpt-oss-20b                             — third vendor

Every rung sends `reasoning: {enabled: false}` and carries the skill-laden
editorial system prompt. If all rungs fail, the caller's deterministic renderer
runs — a dead writer degrades quality but never blanks the edition.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any

import httpx

logger = logging.getLogger("rugbrain.writer")

GATEWAY = os.getenv("RAG_WRITER_URL", "http://127.0.0.1:4000/v1/chat/completions")
GATEWAY_KEY_FILE = os.getenv("RAG_WRITER_KEY_FILE", "/srv/secrets/litellm_master_key")

#: (model, human label) — low-volume provider first, then independent vendors.
FREE_LANES: tuple[tuple[str, str], ...] = (
    ("kilocode/nvidia/nemotron-3-ultra-550b-a55b:free", "kilocode-nemotron"),
    ("groq/openai/gpt-oss-120b", "groq-oss"),
    ("darkbloom/gpt-oss-20b", "darkbloom-oss"),
)

TIMEOUT = float(os.getenv("RAG_WRITER_TIMEOUT", "60"))
#: With reasoning OFF, a 4-paragraph JSON edition needs ~900 output tokens.
#: 2500 is ample; a reasoning rung that ignores the flag may need more, but the
#: primary rungs write directly.
MAX_TOKENS = int(os.getenv("RAG_WRITER_MAX_TOKENS", "2500"))
TEMPERATURE = float(os.getenv("RAG_WRITER_TEMPERATURE", "0.4"))

#: Reasoning off is the whole point: these are writer models, not thinkers.
#: Some gateways reject the field, so a 400 with it triggers one retry without.
DISABLE_REASONING: dict[str, Any] = {"enabled": False}

#: One retry per rung; an empty completion is usually a transient tool hiccup.
LANE_RETRIES = int(os.getenv("RAG_WRITER_RETRIES", "2"))


class AllLanesFailed(Exception):
    """Every writer lane failed; the caller must fall back or blank the edition."""


def _key() -> str:
    try:
        with open(GATEWAY_KEY_FILE, encoding="utf-8") as fh:
            key = fh.read().strip()
        if key:
            return key
    except OSError:
        pass
    return os.getenv("LITELLM_MASTER_KEY", "")


def _strip_think(text: str) -> str:
    if "</think>" in text:
        text = text.split("</think>", 1)[1]
    return text.strip()


def _payload(model: str, system: str, notes: str, *, reasoning: bool) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": notes[:9000]},
        ],
        "temperature": TEMPERATURE,
        "max_tokens": MAX_TOKENS,
    }
    if reasoning:
        body["reasoning"] = DISABLE_REASONING
    return body


def _extract_text(resp: httpx.Response) -> tuple[str, str]:
    """The assistant text from a response, or ``("", error)`` on failure.

    One attempt's worth of parsing, so `_call` only owns the retry loop.
    """
    try:
        choices = resp.json().get("choices") or []
    except ValueError:
        return "", "bad json"
    if not choices:
        return "", "no choices"
    text = _strip_think(str((choices[0].get("message") or {}).get("content") or ""))
    return text, "" if text else "empty content"


async def _call(client: httpx.AsyncClient, model: str, system: str, notes: str) -> str | None:
    """One completion; None on any failure so the caller falls through.

    Tries with `reasoning: off` first (the fast path), then once without it for
    gateways that reject the field.
    """
    started = time.monotonic()
    last_error = ""
    for reasoning in (True, False):
        try:
            resp = await client.post(
                GATEWAY,
                headers={
                    "Authorization": f"Bearer {_key()}",
                    "Content-Type": "application/json",
                },
                json=_payload(model, system, notes, reasoning=reasoning),
            )
        except httpx.HTTPError as exc:
            last_error = str(exc)[:80]
            continue
        if resp.status_code == 400 and reasoning:
            continue  # gateway rejects the field — retry without
        if resp.status_code != 200:
            last_error = f"http {resp.status_code}"
            continue
        text, error = _extract_text(resp)
        if not text:
            last_error = error
            continue
        logger.info(
            "writer_lane_ok lane=%s chars=%d elapsed=%.1fs reasoning_off=%s",
            model,
            len(text),
            time.monotonic() - started,
            reasoning,
        )
        return text
    logger.warning("writer_lane_failed lane=%s err=%s", model, last_error or "empty")
    return None


async def write(
    system: str,
    notes: str,
    *,
    lanes: tuple[tuple[str, str], ...] | None = None,
) -> dict[str, Any]:
    """Write through the first lane that answers.

    Returns ``{"text", "lane", "attempts"}``. Raises :class:`AllLanesFailed`
    when every lane failed, so the caller degrades loudly.
    """
    attempts: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        for model, label in lanes or FREE_LANES:
            for attempt in range(1, LANE_RETRIES + 1):
                text = await _call(client, model, system, notes)
                if text:
                    attempts.append({"lane": label, "ok": True, "attempt": attempt})
                    return {"text": text, "lane": label, "attempts": attempts}
            attempts.append({"lane": label, "ok": False, "attempt": LANE_RETRIES})
            logger.warning("writer_lane_exhausted lane=%s", label)
    raise AllLanesFailed(f"all {len(attempts)} lanes failed: {[a['lane'] for a in attempts]}")


__all__ = ["FREE_LANES", "AllLanesFailed", "write"]
