"""Candles come from the immutable monthly archive, never a chart endpoint."""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime

import httpx
import pytest
import respx

from rugbrain.pit.archive import VISION_HOST, ArchiveError, fetch_month, kline_url

SYMBOL, INTERVAL, MONTH = "BTCUSDT", "1d", "2026-09"
URL = f"https://{VISION_HOST}/data/spot/monthly/klines/{SYMBOL}/{INTERVAL}/{SYMBOL}-{INTERVAL}-{MONTH}.zip"


def _zip(rows: list[str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(f"{SYMBOL}-{INTERVAL}-{MONTH}.csv", "\n".join(rows) + "\n")
    return buffer.getvalue()


def test_url_is_monthly_immutable_and_pinned_to_the_archive_host() -> None:
    url = kline_url(SYMBOL, INTERVAL, MONTH)

    assert url == URL
    assert "?" not in url and "chart" not in url
    assert url.endswith(f"{SYMBOL}-{INTERVAL}-{MONTH}.zip")
    with pytest.raises(ValueError):
        kline_url(SYMBOL, INTERVAL, "2026-9")


@respx.mock
async def test_archive_rows_keep_the_exchange_open_time() -> None:
    row = "1759276800000,114000.0,115500.0,113000.0,115000.0,1234.5,1759363199999,141000000.0,900,600,70000000.0,0"
    respx.get(URL).mock(return_value=httpx.Response(200, content=_zip([row])))

    (kline,) = await fetch_month(SYMBOL, INTERVAL, MONTH)

    assert kline.open_time == datetime.fromtimestamp(1759276800000 / 1000, UTC)
    assert (kline.open, kline.close, kline.trades) == (114000.0, 115000.0, 900)
    assert kline.quote_volume == 141000000.0


@respx.mock
async def test_unpublished_month_is_unknown_not_an_error() -> None:
    respx.get(url__startswith=f"https://{VISION_HOST}/").mock(
        return_value=httpx.Response(404)
    )

    assert await fetch_month(SYMBOL, INTERVAL, "2099-01") == []


@respx.mock
async def test_a_corrupt_archive_raises_rather_than_returning_nothing() -> None:
    respx.get(URL).mock(return_value=httpx.Response(200, content=b"not-a-zip"))

    with pytest.raises(ArchiveError):
        await fetch_month(SYMBOL, INTERVAL, MONTH)
