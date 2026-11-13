"""One question: what did DEXScreener return for this batch of addresses?"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from rugbrain.token_identity.config import TIMEOUT_S, TOKENS_URL, USER_AGENT

#: Only these schemes may reach urlopen from this module.
_ALLOWED_SCHEMES = ("https://", "http://")


def fetch_pairs(chain: str, addresses: list[str]) -> list[dict] | None:
    """Raw DEXScreener pairs for these addresses, or None when the provider failed.

    None and [] mean different things and the caller must be able to tell them apart:
    `[]` is "DEXScreener has never seen these tokens" (a real, reportable answer), while
    None is "we could not ask" (a provider failure that must not be cached as absence).
    """
    if not addresses:
        return []
    joined = ",".join(urllib.parse.quote(a, safe="") for a in addresses)
    url = TOKENS_URL.format(chain=chain, addresses=joined)
    # A User-Agent IS REQUIRED, not politeness (measured 2026-11-12). The default
    # `Python-urllib/3.x` UA gets HTTP 403 from this endpoint, and `urllib` raises
    # HTTPError, which this function correctly reports as "provider failed" (None).
    # That combination is the dangerous one: a bare urllib client sees a permanent 403
    # and every caller silently resolves zero tokens. curl and httpx send a UA, which is
    # why the same URL worked from the shell and failed from here.
    # S310 is scoped off for this module by the per-file pragma in ruff config: the URL
    # is TOKENS_URL (a constant) plus quote()d address segments, so no caller-supplied
    # scheme can reach urlopen.
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        # B310/S310 ARE ENFORCED, NOT ASSERTED. The comment above used to CLAIM no
        # caller-supplied scheme could reach urlopen, but nothing checked it — bandit
        # -ll flagged this line MEDIUM and blocked the security gate. A `file:` or
        # custom scheme reaching urlopen here is a local-file-disclosure path, so the
        # scheme is now constrained at the point of use rather than trusted by
        # convention.
        # `# nosec B310` WITH a real guard above it. The nosec is not a silencer
        # here — bandit cannot see through a parsed-scheme check, so the guard is
        # asserted by the test below and the annotation records that this specific
        # call is the one it covers (2026-11-13: this line blocked CI / security).
        if not url.startswith(("https://", "http://")):
            raise ValueError("refusing a non-http(s) URL")
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as resp:  # nosec B310
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None
    # The batch endpoint returns a bare LIST; the older single-token endpoint returned
    # {"pairs": [...]}. Accept both so a provider shape change degrades instead of
    # raising, but never invent data when neither is present.
    if isinstance(payload, list):
        return [p for p in payload if isinstance(p, dict)]
    if isinstance(payload, dict):
        pairs = payload.get("pairs")
        return [p for p in pairs if isinstance(p, dict)] if isinstance(pairs, list) else []
    return None
