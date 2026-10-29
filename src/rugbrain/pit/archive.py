"""Candles from an immutable exchange archive — never from a chart endpoint.

``data.binance.vision`` monthly kline archives are content-addressed by month and
never rewritten, so a backtest that reads ``BTCUSDT-1d-2026-09.zip`` gets the same
bytes next year. Chart endpoints (``prices/chart``, any ``…/chart?span=``) are
**not** candle-aligned — DefiLlama's measured spacing is 86,460 s — so they are
valuation inputs only and are deliberately absent from this module.

Each CSV row is ``open_time(ms), open, high, low, close, volume, close_time,
quote_volume, trades, …``; we keep the nine columns an indicator actually uses.
"""

from __future__ import annotations

import csv
import io
import logging
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

log = logging.getLogger(__name__)

VISION_HOST = "data.binance.vision"
VISION_BASE = f"https://{VISION_HOST}/data/spot/monthly/klines"
TIMEOUT_S = 60.0
USER_AGENT = "rugbrain-pit/1.0 (+https://rugmunch.io)"


class ArchiveError(RuntimeError):
    """The archive could not be read. Never replaced with synthetic candles."""


@dataclass(frozen=True, slots=True)
class Kline:
    """One archived candle, timestamped by the exchange."""

    open_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    quote_volume: float
    trades: int


def kline_url(symbol: str, interval: str, month: str) -> str:
    """Immutable monthly archive URL; ``month`` is ``YYYY-MM``."""
    if len(month) != 7 or month[4] != "-":
        raise ValueError(f"month must be YYYY-MM, got {month!r}")
    name = f"{symbol.upper()}-{interval}-{month}.zip"
    return f"{VISION_BASE}/{symbol.upper()}/{interval}/{name}"


def _rows(payload: bytes, symbol: str) -> list[Kline]:
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            name = archive.namelist()[0]
            text = archive.read(name).decode("utf-8")
    except (zipfile.BadZipFile, IndexError, UnicodeDecodeError) as exc:
        raise ArchiveError(
            f"{symbol}: unreadable archive ({type(exc).__name__})"
        ) from exc
    out: list[Kline] = []
    for row in csv.reader(io.StringIO(text)):
        if not row or not row[0].isdigit():
            continue  # header line, if the archive grew one
        if len(row) < 9:
            raise ArchiveError(f"{symbol}: short kline row ({len(row)} columns)")
        out.append(
            Kline(
                open_time=datetime.fromtimestamp(int(row[0]) / 1000, UTC),
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=float(row[5]),
                quote_volume=float(row[7]),
                trades=int(row[8]),
            )
        )
    return out


async def fetch_month(
    symbol: str,
    interval: str,
    month: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> list[Kline]:
    """Download one immutable monthly archive; ``[]`` when the month is not published."""
    url = kline_url(symbol, interval, month)
    own = client is None
    http = client or httpx.AsyncClient(
        timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT}
    )
    try:
        response = await http.get(url)
        if response.status_code == 404:
            log.warning("binance_vision_unpublished symbol=%s month=%s", symbol, month)
            return []
        if response.status_code == 429:
            log.warning("binance_vision_rate_limited symbol=%s", symbol)
            return []
        if response.status_code != 200:
            raise ArchiveError(f"{symbol} {month}: HTTP {response.status_code}")
        payload: Any = response.content
        if not isinstance(payload, bytes) or not payload:
            raise ArchiveError(f"{symbol} {month}: empty body")
        return _rows(payload, symbol)
    except httpx.HTTPError as exc:
        raise ArchiveError(f"{symbol} {month}: {type(exc).__name__}") from exc
    finally:
        if own:
            await http.aclose()


__all__ = [
    "VISION_BASE",
    "VISION_HOST",
    "ArchiveError",
    "Kline",
    "fetch_month",
    "kline_url",
]
