"""Ghost Admin API adapter: idempotent upsert, exact title, dry-run, failures.

No network: every HTTP call goes through ``httpx.MockTransport`` injected at the
client module's DI seam, so these tests assert the wire shape Ghost actually
receives (method, path, body) and not just the return value.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

import httpx
import pytest

from rugbrain import daily_rug_ghost_client as client
from rugbrain.daily_rug_ghost import GhostStoryStore
from rugbrain.daily_rug_ghost_auth import admin_jwt
from rugbrain.daily_rug_ghost_payload import PayloadError, build_post
from rugbrain.daily_rug_store import FileStoryStore, default_store

KEY = "0123456789abcdef01234567:" + "ab" * 32
SITE = "https://rugmunch.io"
SLUG = "daily-rug-2026-10-24-bridge-key-compromise-drain"
CONFIG = client.GhostConfig(base_url="http://ghost.test", admin_key=KEY, status="draft")

STORY: dict[str, Any] = {
    "slug": SLUG,
    "url": f"{SITE}/story/{SLUG}",
    "topic": "bridge key compromise drain",
    "title": "Bridge Keys Drained After Validator Compromise",
    "dek": "The brief draws on 4 sources from 3 publishers.",
    "date": "2026-10-24",
    "sections": [
        {"heading": "What happened", "body": "According to Chainalysis, keys were drained [1]."},
        {"heading": "Why it matters", "body": "According to The Block, users are exposed [2]."},
        {"heading": "The mechanism", "body": "According to Rekt, the proxy was upgraded [3]."},
        {"heading": "Who is exposed", "body": "No counterparties are named [1]."},
        {"heading": "Open questions", "body": "Loss size remains unreported [1]."},
    ],
    "sources": [
        {
            "id": 1,
            "title": "Bridge drained",
            "publisher": "Chainalysis",
            "url": "https://a.example/x",
        }
    ],
    "open_graph": {"og:image": f"{SITE}/og/daily-rug.png", "og:image:alt": "Rug Munch Daily Rug"},
    "disclaimer": "Not investment advice.",
    "distribution": {
        "telegram": {"text": "brief", "chars": 5, "limit": 4096, "url": f"{SITE}/story/{SLUG}"}
    },
}


def _post(**over) -> dict[str, Any]:
    base = {
        "id": "p1",
        "slug": SLUG,
        "url": f"https://blog.rugmunch.io/{SLUG}/",
        "status": "draft",
        "created_at": "2026-10-24T10:00:00.000Z",
        "updated_at": "2026-10-24T10:00:00.000Z",
    }
    return {**base, **over}


class FakeGhost:
    """Minimal stateful Ghost Admin API: list-by-slug, create, update."""

    def __init__(self, *, fail: int = 0) -> None:
        self.posts: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, str]] = []
        self.bodies: list[dict[str, Any]] = []
        self.fail = fail

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path))
        if self.fail:
            return httpx.Response(503, text="down")
        body = json.loads(request.content or b"{}")
        if request.method == "GET":
            slug = request.url.params["filter"].removeprefix("slug:")
            found = [p for p in self.posts.values() if p["slug"] == slug]
            return httpx.Response(200, json={"posts": found})
        payload = body["posts"][0]
        if request.method == "POST":
            post = _post(
                id="new",
                slug=payload["slug"],
                **{k: payload[k] for k in ("status",) if k in payload},
            )
            post["canonical_url"] = payload["canonical_url"]
            self.posts[post["id"]] = post
            self.bodies.append(payload)
            return httpx.Response(201, json={"posts": [post]})
        assert payload["updated_at"], "a PUT without updated_at is rejected by Ghost"
        post = _post(id="new", slug=payload["slug"], updated_at="2026-10-24T11:00:00.000Z")
        post["canonical_url"] = payload["canonical_url"]
        self.posts[post["id"]] = post
        self.bodies.append(payload)
        return httpx.Response(200, json={"posts": [post]})


def _factory(ghost: FakeGhost) -> Any:
    def build(**kwargs: Any) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(ghost), **kwargs)

    return build


@pytest.fixture
def ghost(monkeypatch: pytest.MonkeyPatch) -> FakeGhost:
    fake = FakeGhost()
    monkeypatch.setattr(client, "_CLIENT_FACTORY", _factory(fake))
    return fake


def test_jwt_is_signed_with_the_hex_secret() -> None:
    token = admin_jwt(KEY, now=1_700_000_000)
    head, claims, signature = token.split(".")
    header = json.loads(base64.urlsafe_b64decode(head + "=="))
    body = json.loads(base64.urlsafe_b64decode(claims + "=="))
    kid, secret = KEY.split(":", 1)
    assert header == {"alg": "HS256", "typ": "JWT", "kid": kid}
    assert body["aud"] == "/admin/" and body["exp"] - body["iat"] <= 300
    expected = hmac.new(bytes.fromhex(secret), f"{head}.{claims}".encode(), hashlib.sha256)
    assert signature == base64.urlsafe_b64encode(expected.digest()).rstrip(b"=").decode()


def _assert_post_identity(post: dict) -> None:
    assert post["title"] == STORY["title"]
    assert post["slug"] == SLUG
    assert post["custom_excerpt"] == STORY["dek"]
    assert post["canonical_url"] == STORY["url"]
    assert post["status"] == "draft"


def _assert_post_media_and_body(post: dict) -> None:
    assert post["feature_image"] == f"{SITE}/og/daily-rug.png"
    assert post["feature_image_alt"] == "Rug Munch Daily Rug"
    assert post["feature_image_caption"]
    assert [t["name"] for t in post["tags"]][:3] == ["daily-rug", "market-intel", "crypto-briefing"]
    assert post["html"].count("<h2>") == 4 + 1  # 2-4 paragraphs + the sources heading
    assert f'href="{STORY["url"]}"' in post["html"]


def test_payload_carries_title_teaser_canonical_image_and_tags() -> None:
    post = build_post(STORY, status="draft")
    _assert_post_identity(post)
    _assert_post_media_and_body(post)


def test_payload_refuses_a_thin_story() -> None:
    thin = {**STORY, "sections": STORY["sections"][:1]}
    with pytest.raises(PayloadError):
        build_post(thin)


def _assert_record_links(record: dict) -> None:
    assert record["url"] == STORY["url"]
    assert record["canonical_url" if "canonical_url" in record else "url"] == STORY["url"]
    assert record["distribution"]["telegram"]["url"] == STORY["url"]
    assert record["ghost"]["id"] == "new"


def _assert_one_post_two_revisions(ghost: FakeGhost, first: dict, second: dict) -> None:
    assert [m for m, _ in ghost.calls] == ["GET", "POST", "GET", "PUT"]
    assert len(ghost.posts) == 1, "a re-run must not duplicate the post"
    assert first["revision"] == 1 and second["revision"] == 2
    _assert_record_links(first)
    _assert_record_links(second)


def test_upsert_creates_then_updates_the_same_post(ghost: FakeGhost) -> None:
    store = GhostStoryStore(config=CONFIG)
    first = store.upsert(STORY)
    second = store.upsert(STORY)
    _assert_one_post_two_revisions(ghost, first, second)
    assert ghost.bodies[0]["status"] == "draft"


def test_get_reads_back_by_slug(ghost: FakeGhost) -> None:
    store = GhostStoryStore(config=CONFIG)
    store.upsert(STORY)
    found = store.get(SLUG)
    assert found is not None and found["url"] == STORY["url"]
    assert found["ghost"]["slug"] == SLUG


def test_get_returns_none_for_an_unknown_slug(ghost: FakeGhost) -> None:
    assert GhostStoryStore(config=CONFIG).get(SLUG) is None


def test_failed_ghost_raises_and_marks_nothing_published(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeGhost(fail=1)
    monkeypatch.setattr(client, "_CLIENT_FACTORY", _factory(fake))
    store = GhostStoryStore(
        config=client.GhostConfig(
            base_url="http://ghost.test", admin_key=KEY, attempts=2, backoff=0.0
        )
    )
    with pytest.raises(client.GhostError) as raised:
        store.upsert(STORY)
    assert raised.value.code == "ghost_unavailable"
    assert fake.posts == {}
    fake.fail = 0
    assert store.get(SLUG) is None, "a failed write must leave nothing published"


def test_dry_run_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(**kwargs: Any) -> httpx.Client:
        raise AssertionError("dry-run must not open a connection")

    monkeypatch.setattr(client, "_CLIENT_FACTORY", explode)
    store = GhostStoryStore(config=client.GhostConfig(admin_key=KEY, dry_run=True))
    record = store.upsert(STORY)
    assert record["url"] == STORY["url"]
    assert record["ghost"]["dry_run"] is True
    assert record["ghost"]["payload"]["status"] == "draft"


def test_default_store_selects_ghost_from_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setenv("RUGBRAIN_STORY_STORE", "ghost")
    assert isinstance(default_store(), GhostStoryStore)
    monkeypatch.delenv("RUGBRAIN_STORY_STORE")
    monkeypatch.setenv("RUGBRAIN_STORY_DIR", str(tmp_path / "stories"))
    assert isinstance(default_store(), FileStoryStore)
