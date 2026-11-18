"""One question: is this token a PAID placement, and how much did it pay?"""

from __future__ import annotations


def boost_of(pair: dict | None) -> int:
    """DEXScreener's paid-boost total for this token, in their internal unit; 0 = none.

    WHY THIS IS A FIELD AND NOT A FLAG. `boosts.totalAmount` is a spend, and spend
    correlates with how hard a project is pushing. A boolean "boosted" hides the
    difference between a token that paid for one slot and one that paid for the maximum,
    and that difference is the interesting part when a placement shows up in a ranking.

    Measured 2026-11-12: `/token-boosts/top/v1` returned 26 active placements, each with
    `totalAmount` (e.g. 500). A token absent from that feed reports 0 here.

    This is reported SEPARATELY from any ranking score on purpose: paid placement is a
    disclosure, never a ranking input. Mixing the two is how a site ends up unable to
    say honestly why a token is at the top.
    """
    if not pair:
        return 0
    boosts = pair.get("boosts")
    if isinstance(boosts, dict):
        try:
            return int(boosts.get("totalAmount") or 0)
        except (TypeError, ValueError):
            return 0
    return 0
