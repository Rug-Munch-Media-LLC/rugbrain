"""One question: what did DEXScreener return for this batch of addresses?"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from rugbrain.token_identity.config import TIMEOUT_S, TOKENS_URL, USER_AGENT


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
        # S310: the URL is built from TOKENS_URL, a module constant, plus address
        # segments passed through urllib.parse.quote. No caller-supplied scheme can
        # reach urlopen, which is the case this rule exists to catch.
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as resp:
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
