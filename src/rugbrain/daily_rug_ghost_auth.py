"""SPDX-License-Identifier: MIT

Copyright (c) 2026 Rug Munch Media LLC

Ghost Admin API authentication.

Ghost's Admin API does not accept the API key itself. It accepts an **HS256
JWT** signed with the key:

* ``kid``      = the id half of ``id:secret``
* signing key  = the *hex-decoded* secret half
* ``aud``      = ``/admin/``
* ``exp - iat`` ≤ 300s (Ghost rejects anything longer)
* header       = ``Authorization: Ghost <jwt>``

Minting is stdlib only (hmac + hashlib), so the publisher carries no extra
dependency and the token is assertable in a test without a Ghost instance.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

MAX_TTL = 300


class GhostError(RuntimeError):
    """A Ghost call failed. ``code`` is stable, ``detail`` is diagnostic only."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}" if detail else code)


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def admin_jwt(admin_key: str, *, now: int | None = None, ttl: int = MAX_TTL) -> str:
    """Sign the Admin API JWT from an ``id:secret`` key."""
    kid, _, secret = admin_key.partition(":")
    if not kid or not secret:
        raise GhostError("ghost_key_malformed", "expected id:secret")
    issued = int(now if now is not None else time.time())
    header = _b64url(
        json.dumps({"alg": "HS256", "typ": "JWT", "kid": kid}, separators=(",", ":")).encode()
    )
    claims = {"iat": issued, "exp": issued + min(int(ttl), MAX_TTL), "aud": "/admin/"}
    payload = _b64url(json.dumps(claims, separators=(",", ":")).encode())
    try:
        key_bytes = bytes.fromhex(secret)
    except ValueError:
        key_bytes = secret.encode()
    signing_input = f"{header}.{payload}".encode()
    signature = _b64url(hmac.new(key_bytes, signing_input, hashlib.sha256).digest())
    return f"{header}.{payload}.{signature}"
