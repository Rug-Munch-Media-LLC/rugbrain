"""Where the identity data comes from, and the provider's own hard limits."""

from __future__ import annotations

#: DEXScreener token lookup. The chain goes in the PATH, not a query param.
TOKENS_URL = "https://api.dexscreener.com/tokens/v1/{chain}/{addresses}"

#: Verified 2026-11-12: 30 addresses per call. A 31st is silently ignored rather than
#: rejected, so this constant is the only thing preventing a caller believing they
#: asked about 100 tokens and got 30 answers.
BATCH_SIZE = 30

#: Free tier, keyless. 300 req/min for this endpoint family; we batch, so a 100-token
#: page is 4 requests and a full refresh of 1,000 tokens is 34.
TIMEOUT_S = 15.0

#: Sent on every request. NOT optional: this endpoint answers HTTP 403 to the default
#: `Python-urllib/3.x` User-Agent, and the failure looks exactly like an outage.
USER_AGENT = "rugmunch-intel/1.0 (+https://rugmunch.io)"
