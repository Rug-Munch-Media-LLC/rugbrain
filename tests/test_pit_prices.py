"""Historical prices carry the provider's timestamp, and degrade to unknown."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import respx

from rugbrain.pit.prices import HISTORICAL_URL, historical_price

AT = datetime(2026, 10, 22, tzinfo=UTC)
USDT = "0xdAC17F958D2ee523a2206206994597C13D831ec7"
COIN = f"ethereum:{USDT.lower()}"
PROVIDER_TS = 1792620000  # 2026-10-21T22:00Z — earlier than AT
ROUTE = "https://coins.llama.fi/prices/historical/"


def _payload(ts: int = PROVIDER_TS) -> dict[str, object]:
    return {
        "coins": {
            COIN: {
                "price": 1.0001,
                "symbol": "USDT",
                "confidence": 0.99,
                "timestamp": ts,
            }
        }
    }


@respx.mock
async def test_returned_timestamp_is_stored_not_the_requested_one() -> None:
    route = respx.get(HISTORICAL_URL.format(at=int(AT.timestamp()), coin=COIN)).mock(
        return_value=httpx.Response(200, json=_payload())
    )

    point = await historical_price("ethereum", USDT.upper(), AT)

    assert route.called
    assert point is not None
    assert point.timestamp == PROVIDER_TS
    assert point.observed_at == datetime.fromtimestamp(PROVIDER_TS, UTC)
    assert point.observed_at != AT


@respx.mock
async def test_rate_limit_is_unknown_not_a_number() -> None:
    respx.get(url__startswith=ROUTE).mock(
        return_value=httpx.Response(429, headers={"retry-after": "30"})
    )

    assert await historical_price("ethereum", "0xabc", AT) is None


@respx.mock
async def test_a_future_timestamp_is_rejected_as_lookahead() -> None:
    respx.get(url__startswith=ROUTE).mock(
        return_value=httpx.Response(200, json=_payload(ts=int(AT.timestamp()) + 3600))
    )

    assert await historical_price("ethereum", "0xabc", AT) is None


@respx.mock
async def test_missing_coin_is_unknown() -> None:
    respx.get(url__startswith=ROUTE).mock(
        return_value=httpx.Response(200, json={"coins": {}})
    )

    assert await historical_price("ethereum", "0xabc", AT) is None
