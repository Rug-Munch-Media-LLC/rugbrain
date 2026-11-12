"""One canonical answer to "what is this token, and where does it live online?".

WHY ONE MODULE (measured 2026-11-12)
    Token identity was reconstructed in FOUR places with four different endpoints and
    no shared rules:

        market_awareness.py   /token-profiles/latest/v1, /token-boosts/latest/v1
        market_context.py     /latest/dex/tokens
        market_snapshot.py    /latest/dex/search
        trending_fusion/sources.py  /latest/dex/search?q=

    and the frontend had THREE separate TokenIcon components, one of which fetched
    DEXScreener per icon (an N+1: 100 tokens = 100 requests where one would do).

    The result was exactly what a duplicate source of truth always produces: some
    tokens showed a real icon, some a monogram, some nothing, depending on which code
    path rendered them. "No fake icons, real application throughout" is a statement
    about there being ONE source, not about a better fallback.

THE SYSTEM, AND WHY THIS ONE
    DEXScreener `/tokens/v1/{chain}/{addresses}`
      * batched — 30 addresses per call (verified 2026-11-12), so a 100-token page is
        FOUR requests, not 100
      * keyless and free — no quota to exhaust, so it cannot silently stop working the
        way a metered provider does
      * authoritative for what we need: `info.imageUrl` (the icon the token's own
        project published), `info.socials`, `info.websites`, and `boosts.totalAmount`
        for paid placement
      * empty result is `[]` with HTTP 200, so "unknown token" is distinguishable from
        "provider down" without guessing

    A paid icon provider adds cost and a failure mode for data that is already free.

WHAT THIS MODULE GUARANTEES
    * ONE request per 30 tokens, whatever the caller does
    * a token with no image gets `icon=None` — never a stand-in URL, never a plausible
      wrong token's logo. The frontend renders its deterministic monogram for None, so
      the page is never broken and never lies.
    * paid placement is a first-class field (`boost_amount`), not an inference

ONE FUNCTION PER MODULE, per the fleet modularity canon: each file answers exactly one
question, and the dependency order is one-way with no cycles.
"""
