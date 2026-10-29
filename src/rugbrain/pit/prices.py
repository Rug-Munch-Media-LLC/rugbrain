"""Historical prices from DefiLlama, carrying the timestamp the provider returned.

``prices/historical/{ts}/{chain}:{addr}`` answers with the price *and* the
timestamp it belongs to. We store **that** timestamp — never the ``at`` we asked
for — because a re-derived stamp silently claims the price was observed at a time
the provider never asserted.

Returned timestamp LATER than the request is a lookahead leak, so the point is
rejected rather than used. 429 / 5xx / missing coin all return ``None`` (unknown):
a wrong number is worse than no number.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

log = logging.getLogger(__name__)

HISTORICAL_URL = "https://coins.llama.fi/prices/historical/{at}/{coin}"
TIMEOUT_S = 20.0
USER_AGENT = "rugbrain-pit/1.0 (+https://rugmunch.io)"
LOOKAHEAD_TOLERANCE_S = 0


@dataclass(frozen=True, slots=True)
class PricePoint:
    """One historical price with the provider's own observation time."""

    coin: str
    price: float
    symbol: str
    confidence: float
    timestamp: int
    observed_at: datetime


async def historical_price(
    chain: str,
    address: str,
    at: datetime,
    *,
    client: httpx.AsyncClient | None = None,
) -> PricePoint | None:
    """Price of ``chain:address`` as of ``at``, or None when it cannot be known."""
    coin = f"{chain}:{address.strip().lower()}"
    url = HISTORICAL_URL.format(at=int(at.timestamp()), coin=coin)
    own = client is None
    http = client or httpx.AsyncClient(timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT})
    try:
        response = await http.get(url)
        if response.status_code == 429:
            log.warning("defillama_rate_limited coin=%s", coin)
            return None
        if response.status_code != 200:
            log.warning("defillama_status coin=%s status=%d", coin, response.status_code)
            return None
        return _point(response.json(), coin, at)
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        log.warning("defillama_error coin=%s error=%s", coin, type(exc).__name__)
        return None
    finally:
        if own:
            await http.aclose()


def _point(body: object, coin: str, at: datetime) -> PricePoint | None:
    """Turn one DefiLlama payload into a point, or None when it cannot be trusted."""
    row = (body.get("coins") or {}).get(coin) if isinstance(body, dict) else None
    if not isinstance(row, dict):
        log.warning("defillama_no_coin coin=%s", coin)
        return None
    timestamp = int(row["timestamp"])
    if timestamp > int(at.timestamp()) + LOOKAHEAD_TOLERANCE_S:
        log.warning(
            "defillama_lookahead coin=%s returned=%d requested=%d",
            coin,
            timestamp,
            int(at.timestamp()),
        )
        return None
    return PricePoint(
        coin=coin,
        price=float(row["price"]),
        symbol=str(row.get("symbol") or ""),
        confidence=float(row.get("confidence") or 0.0),
        timestamp=timestamp,
        observed_at=datetime.fromtimestamp(timestamp, UTC),
    )


__all__ = ["HISTORICAL_URL", "PricePoint", "historical_price"]
