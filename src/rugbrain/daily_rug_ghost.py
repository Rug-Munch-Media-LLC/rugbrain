"""SPDX-License-Identifier: MIT

Copyright (c) 2026 Rug Munch Media LLC

Ghost Admin API adapter for the Daily Rug store seam.

``daily_rug_publish`` hands a story to ``StoryStore.upsert`` and nothing else:
whatever the store is, the contract is "one record per slug, upserted". This
module is that store for Ghost — it does not re-implement publication, it
implements the seam. Transport lives in :mod:`rugbrain.daily_rug_ghost_client`.

Idempotency is by **slug**: the post is looked up first, the existing post is
``PUT``, and ``POST`` only happens when Ghost has no post for that slug. A
re-run updates, never duplicates.

Writes are opt-in: ``status`` defaults to ``draft`` (``RUGBRAIN_GHOST_STATUS``),
so an accidental run cannot publish to the public feed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from rugbrain.daily_rug_ghost_auth import GhostError
from rugbrain.daily_rug_ghost_client import (
    GhostConfig,
    find_by_slug,
    ghost_config,
    write_post,
)
from rugbrain.daily_rug_ghost_payload import PayloadError, build_post, canonical_url

__all__ = [
    "GhostConfig",
    "GhostError",
    "GhostPayloadError",
    "GhostStoryStore",
    "ghost_store",
]


class GhostPayloadError(GhostError):
    """The story cannot be rendered as a Ghost post (contract breach)."""


def _record(story: dict[str, Any], post: dict[str, Any], revision: int) -> dict[str, Any]:
    """The store record: the story, plus where Ghost actually put it."""
    record = dict(story)
    record["url"] = canonical_url(story)
    record["status"] = str(post.get("status") or "draft")
    record["revision"] = revision
    record["updated_at"] = post.get("updated_at")
    record["created_at"] = post.get("created_at") or post.get("updated_at")
    record["ghost"] = {
        "id": post.get("id"),
        "slug": post.get("slug"),
        "url": post.get("url"),
        "status": post.get("status"),
        "updated_at": post.get("updated_at"),
    }
    return record


@dataclass(frozen=True)
class GhostStoryStore:
    """``StoryStore`` over the Ghost Admin API. One post per slug, upserted.

    The store protocol is synchronous, so this uses a blocking client: a
    publish costs one or two round-trips, bounded by ``config.timeout``.
    ``revision`` is 1 for the post that created the slug and 2 for every
    subsequent update — Ghost's ``updated_at`` is the real change lineage and
    is returned alongside it.
    """

    config: GhostConfig
    style: dict[str, Any] | None = None

    def get(self, slug: str) -> dict[str, Any] | None:
        """Read one published/draft post back by slug (None when absent)."""
        post = find_by_slug(slug, self.config)
        if post is None:
            return None
        story = {"slug": slug, "url": post.get("canonical_url") or post.get("url")}
        return _record(story, post, 1)

    def upsert(self, story: dict[str, Any]) -> dict[str, Any]:
        """Create the post, or update the post that already owns this slug."""
        slug = str(story.get("slug") or "")
        try:
            payload = build_post(story, style=self.style, status=self.config.status)
        except PayloadError as exc:
            raise GhostPayloadError("ghost_payload_invalid", str(exc)) from exc
        if self.config.dry_run:
            stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            preview = {
                "id": None,
                "slug": slug,
                "url": None,
                "status": self.config.status,
                "created_at": stamp,
                "updated_at": stamp,
            }
            record = _record(story, preview, 1)
            record["ghost"] = {
                "dry_run": True,
                "status": self.config.status,
                "slug": slug,
                "canonical_url": payload["canonical_url"],
                "payload": payload,
            }
            return record
        existing = find_by_slug(slug, self.config)
        post = write_post(self.config, payload, existing)
        return _record(story, post, 1 if existing is None else 2)


def ghost_store(style: dict[str, Any] | None = None, **overrides: Any) -> GhostStoryStore:
    """A Ghost store from the environment, with optional overrides."""
    return GhostStoryStore(config=ghost_config(**overrides), style=style)
