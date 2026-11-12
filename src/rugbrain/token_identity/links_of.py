"""One question: which social and website links belong to this token?"""

from __future__ import annotations

#: DEXScreener link types we keep, mapped to the name a UI shows. Anything else the
#: provider adds later is preserved under its own type rather than dropped, so an
#: unrecognised channel still reaches a caller that wants it.
KNOWN_TYPES = {
    "twitter": "x",
    "x": "x",
    "telegram": "telegram",
    "discord": "discord",
    "website": "website",
    "github": "github",
    "medium": "medium",
    "instagram": "instagram",
    "tiktok": "tiktok",
    "youtube": "youtube",
}

_SCHEMES = ("https://", "http://")


def _clean(url: object) -> str | None:
    if not isinstance(url, str):
        return None
    cleaned = url.strip()
    return cleaned if cleaned.lower().startswith(_SCHEMES) else None


def links_of(pair: dict | None) -> dict[str, list[str]]:
    """Social and website links, grouped by channel, de-duplicated.

    A LINK FROM THE TOKEN'S OWN PROJECT LISTING ONLY. These are published by the token's
    project via DEXScreener; none is inferred from a domain that "looks related", because
    linking a scam's site as a real project's is worse than showing no link at all.

    Grouped by channel because that is how a caller uses them: a UI needs "the X link",
    not an unordered pile. Values are lists because duplicates are common (a project
    lists the same X twice under different labels) and a caller should not have to
    dedupe.
    """
    if not pair:
        return {}
    info = pair.get("info")
    if not isinstance(info, dict):
        return {}
    out: dict[str, list[str]] = {}
    entries: list[tuple[str, object]] = []
    for item in info.get("socials") or []:
        if isinstance(item, dict):
            entries.append((str(item.get("type", "")).lower(), item.get("url")))
    for item in info.get("websites") or []:
        if isinstance(item, dict):
            entries.append(("website", item.get("url")))
    for raw_type, raw_url in entries:
        url = _clean(raw_url)
        if not url:
            continue
        channel = KNOWN_TYPES.get(raw_type, raw_type or "other")
        bucket = out.setdefault(channel, [])
        if url not in bucket:
            bucket.append(url)
    return out
