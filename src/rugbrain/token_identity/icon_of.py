"""One question: what icon did this token's own project publish?"""

from __future__ import annotations

#: Schemes that are an image. `data:` and `blob:` are excluded deliberately: a stored
#: data URI would be megabytes in a cache row, and a blob URL is meaningless off-origin.
_IMAGE_SCHEMES = ("https://", "http://")


def icon_of(pair: dict | None) -> str | None:
    """The published icon URL for a token, or None when it published none.

    NONE, NEVER A SUBSTITUTE. The whole point of this module is that an icon shown on
    the site is the icon the token's project published. Returning a generic CDN logo, a
    neighbouring token's image, or a generated placeholder here would silently produce
    exactly the "fake icons" problem this replaces. The frontend has a deterministic
    monogram for None, which is honest: it does not claim to be the project's art.

    DEXScreener puts the icon in `info.imageUrl`, and `info` is frequently absent for
    unclaimed tokens - that is a missing icon, not an error.
    """
    if not pair:
        return None
    info = pair.get("info")
    if not isinstance(info, dict):
        return None
    url = info.get("imageUrl")
    if not isinstance(url, str):
        return None
    cleaned = url.strip()
    return cleaned if cleaned.lower().startswith(_IMAGE_SCHEMES) else None
