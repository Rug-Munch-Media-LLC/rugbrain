"""CoinGecko source fetch for the identity build — the only network I/O here.

A free-tier 429 is reported as ``rate_limited`` with no payload. The caller must
treat that as *unknown* and leave the existing table alone; a partial table built
from a half-read list is the failure mode this exists to prevent.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

log = logging.getLogger(__name__)

COINS_URL = "https://api.coingecko.com/api/v3/coins/list?include_platform=true"
PLATFORMS_URL = "https://api.coingecko.com/api/v3/asset_platforms"
TIMEOUT_S = 90.0
USER_AGENT = "rugbrain-identity/1.0 (+https://rugmunch.io)"


@dataclass(frozen=True, slots=True)
class SourceFetch:
    """Outcome of one source read. ``status`` is never inferred from emptiness."""

    status: str
    coins: tuple[Mapping[str, Any], ...] = ()
    platforms: tuple[Mapping[str, Any], ...] = ()
    http_status: int | None = None
    retry_after_s: float | None = None
    detail: str = ""


@dataclass(frozen=True, slots=True)
class _Probe:
    url: str
    label: str


_PROBES: tuple[_Probe, ...] = (
    _Probe(COINS_URL, "coins"),
    _Probe(PLATFORMS_URL, "platforms"),
)


def _retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("retry-after", "").strip()
    try:
        return float(raw) if raw else None
    except ValueError:
        return None


async def fetch_sources(client: httpx.AsyncClient | None = None) -> SourceFetch:
    """Read both payloads, or report exactly why neither was usable."""
    own = client is None
    http = client or httpx.AsyncClient(
        timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT}
    )
    payloads: dict[str, tuple[Mapping[str, Any], ...]] = {}
    try:
        for probe in _PROBES:
            response = await http.get(probe.url)
            if response.status_code == 429:
                log.warning("coingecko_rate_limited source=%s", probe.label)
                return SourceFetch(
                    "rate_limited",
                    http_status=429,
                    retry_after_s=_retry_after(response),
                )
            if response.status_code != 200:
                log.warning(
                    "coingecko_status source=%s status=%d",
                    probe.label,
                    response.status_code,
                )
                return SourceFetch(
                    "unavailable", http_status=response.status_code, detail=probe.label
                )
            body: Any = response.json()
            if not isinstance(body, list) or not body:
                return SourceFetch(
                    "unavailable", http_status=200, detail=f"empty {probe.label}"
                )
            payloads[probe.label] = tuple(
                row for row in body if isinstance(row, Mapping)
            )
    except httpx.HTTPError as exc:
        log.warning("coingecko_transport_error %s", type(exc).__name__)
        return SourceFetch("unavailable", detail=type(exc).__name__)
    finally:
        if own:
            await http.aclose()
    return SourceFetch(
        "ok",
        coins=payloads.get("coins", ()),
        platforms=payloads.get("platforms", ()),
        http_status=200,
    )


__all__ = ["COINS_URL", "PLATFORMS_URL", "SourceFetch", "fetch_sources"]
