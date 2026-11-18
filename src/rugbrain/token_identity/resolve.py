"""One question: what is the identity record for each of these tokens?"""

from __future__ import annotations

from rugbrain.token_identity.best_pair import best_pair
from rugbrain.token_identity.config import BATCH_SIZE
from rugbrain.token_identity.describe import describe
from rugbrain.token_identity.fetch_pairs import fetch_pairs


def resolve(chain: str, addresses: list[str]) -> dict[str, dict]:
    """Identity records keyed by address, for as many addresses as given.

    ONE REQUEST PER 30 TOKENS. Batching here rather than in each caller is the reason
    this module exists: the previous frontend implementation fetched per icon, so a
    100-token page made 100 requests. A caller with 1,000 tokens makes 34.

    A token with no DEXScreener presence is simply ABSENT from the result, which is
    distinct from a record with `icon: None` (present but unpublished). A provider
    failure yields no entry for that batch, never an entry claiming absence - caching a
    failure as "this token has no identity" is how a transient outage becomes permanent
    data loss.
    """
    out: dict[str, dict] = {}
    wanted = [a.strip() for a in addresses if a and a.strip()]
    for start in range(0, len(wanted), BATCH_SIZE):
        batch = wanted[start : start + BATCH_SIZE]
        pairs = fetch_pairs(chain, batch)
        if pairs is None:
            continue
        for address in batch:
            pair = best_pair(pairs, address)
            if pair is not None:
                out[address] = describe(pair)
    return out
