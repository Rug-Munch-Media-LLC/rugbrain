"""SPDX-License-Identifier: MIT

Copyright (c) 2026 Rug Munch Media LLC

Ghost Admin API transport for the Daily Rug store.

Wire facts that are easy to get wrong and are pinned here:

* Admin auth is an **HS256 JWT**, not the raw key. ``kid`` = the key id, the
  signing secret is the hex-decoded half of ``id:secret``, ``aud`` = ``/admin/``
  and ``exp`` is at most 5 minutes. The header is ``Authorization: Ghost <jwt>``.
* Look up before you write: :func:`find_by_slug` is what makes publication an
  upsert. A ``PUT`` always carries the ``updated_at`` it replaces, because
  Ghost rejects a write without it.
* Every failure raises :class:`GhostError`; nothing is swallowed into an empty
  success, so a caller cannot mistake a 502 for a published story.

Secrets come from the environment or the gopass-rendered file, never from code:
``GHOST_ADMIN_API_KEY`` (or ``GHOST_ADMIN_KEY``), else
``RUGBRAIN_GHOST_KEY_FILE`` (required; no default path is baked in).
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any

import httpx

from rugbrain.daily_rug_ghost_auth import GhostError, admin_jwt
from rugbrain.daily_rug_store import SLUG_RE

DEFAULT_BASE_URL = "http://127.0.0.1:2368"
DEFAULT_SITE_URL = "https://rugmunch.io"
DEFAULT_KEY_FILE = os.environ.get("RUGBRAIN_GHOST_KEY_FILE", "")
DEFAULT_STATUS = "draft"
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
# DI seam: tests swap in a client backed by httpx.MockTransport.
_CLIENT_FACTORY: Any = httpx.Client


@dataclass(frozen=True)
class GhostConfig:
    """Everything one Ghost write needs, resolved once."""

    base_url: str = DEFAULT_BASE_URL
    admin_key: str = ""
    site_url: str = DEFAULT_SITE_URL
    status: str = DEFAULT_STATUS
    dry_run: bool = False
    timeout: float = 15.0
    attempts: int = 3
    backoff: float = 0.5


@dataclass(frozen=True)
class Call:
    """One Admin API request: method + path + optional params/body."""

    method: str
    path: str
    params: dict[str, Any] | None = None
    body: dict[str, Any] | None = None


def _env_flag(name: str) -> bool:
    return (os.getenv(name) or "").strip().lower() in {"1", "true", "yes", "on"}


def _read_key_file(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def _resolve_admin_key() -> str:
    """Explicit key first, then the key file named by the environment."""
    key = (os.getenv("GHOST_ADMIN_API_KEY") or os.getenv("GHOST_ADMIN_KEY") or "").strip()
    if key:
        return key
    return _read_key_file((os.getenv("RUGBRAIN_GHOST_KEY_FILE") or DEFAULT_KEY_FILE).strip())


def _env_fields() -> dict[str, Any]:
    """Every knob this client reads, in one place."""
    return {
        "base_url": (os.getenv("GHOST_URL") or DEFAULT_BASE_URL).strip().rstrip("/"),
        "admin_key": _resolve_admin_key(),
        "site_url": (os.getenv("GHOST_SITE_URL") or DEFAULT_SITE_URL).strip().rstrip("/"),
        "status": (os.getenv("RUGBRAIN_GHOST_STATUS") or DEFAULT_STATUS).strip(),
        "dry_run": _env_flag("RUGBRAIN_GHOST_DRY_RUN"),
        "timeout": float(os.getenv("RUGBRAIN_GHOST_TIMEOUT") or 15.0),
        "attempts": int(os.getenv("RUGBRAIN_GHOST_ATTEMPTS") or 3),
    }


def ghost_config(**overrides: Any) -> GhostConfig:
    """Resolve config from the environment (overrides win, for tests/CLI)."""
    fields = _env_fields()
    fields.update({k: v for k, v in overrides.items() if v is not None})
    return GhostConfig(**fields)


def _headers(config: GhostConfig) -> dict[str, str]:
    if not config.admin_key:
        raise GhostError("ghost_key_not_configured", "set GHOST_ADMIN_API_KEY")
    return {
        "Authorization": f"Ghost {admin_jwt(config.admin_key)}",
        "Content-Type": "application/json",
        "Accept-Version": "v5.0",
        "Origin": config.site_url,
    }


def _attempt(
    config: GhostConfig, call: Call, headers: dict[str, str], factory: Any
) -> tuple[dict[str, Any] | None, bool, str]:
    """One HTTP attempt -> (payload, retryable, error-text)."""
    url = f"{config.base_url}/ghost/api/admin{call.path}"
    try:
        with factory(timeout=config.timeout, follow_redirects=True) as client:
            response = client.request(
                call.method, url, params=call.params, json=call.body, headers=headers
            )
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        return None, True, f"{type(exc).__name__}: {str(exc)[:120]}"
    if response.status_code < 300:
        if response.status_code == 204 or not response.content:
            return {}, False, ""  # 204 is the documented success for DELETE
        try:
            return response.json(), False, ""
        except ValueError as exc:
            raise GhostError("ghost_bad_response", f"non-json {call.path}") from exc
    text = f"status={response.status_code} path={call.path} body={response.text[:160]}"
    return None, response.status_code in RETRY_STATUS, text


def request(
    config: GhostConfig,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
    client_factory: Any = None,
) -> dict[str, Any]:
    """One Admin API call, retried with exponential backoff on 429/5xx/timeouts."""
    call = Call(method=method, path=path, params=params, body=body)
    headers = _headers(config)
    factory = client_factory or _CLIENT_FACTORY
    delay = config.backoff
    last = ""
    for attempt in range(1, max(1, config.attempts) + 1):
        payload, retryable, last = _attempt(config, call, headers, factory)
        if payload is not None:
            return payload
        if not retryable:
            raise GhostError("ghost_http_error", last)
        if attempt < config.attempts:
            time.sleep(delay)
            delay *= 2
    raise GhostError("ghost_unavailable", last or "exhausted retries")


def find_by_slug(
    slug: str, config: GhostConfig, *, client_factory: Any = None
) -> dict[str, Any] | None:
    """The Ghost post for ``slug``, or None. A read failure raises, never lies."""
    if not SLUG_RE.match(slug):
        raise GhostError("ghost_bad_slug", f"invalid slug {slug!r}")
    data = request(
        config,
        "GET",
        "/posts/",
        params={"filter": f"slug:{slug}", "limit": 1, "formats": "html"},
        client_factory=client_factory,
    )
    posts = [p for p in (data.get("posts") or []) if isinstance(p, dict)]
    return posts[0] if posts else None


def write_post(
    config: GhostConfig,
    payload: dict[str, Any],
    existing: dict[str, Any] | None,
    *,
    client_factory: Any = None,
) -> dict[str, Any]:
    """POST a new post, or PUT the existing one so a re-run updates in place."""
    if existing and existing.get("id"):
        body = dict(payload)
        body["updated_at"] = existing.get("updated_at")
        data = request(
            config,
            "PUT",
            f"/posts/{existing['id']}/",
            body={"posts": [body]},
            client_factory=client_factory,
        )
    else:
        data = request(
            config, "POST", "/posts/", body={"posts": [payload]}, client_factory=client_factory
        )
    posts = [p for p in (data.get("posts") or []) if isinstance(p, dict)]
    if not posts:
        raise GhostError("ghost_empty_response", "no post in response")
    return posts[0]
