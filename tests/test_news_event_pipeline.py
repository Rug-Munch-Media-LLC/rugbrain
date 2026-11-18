"""near_dup vector seam + event dedupe on the read path."""

from __future__ import annotations

import pytest

from rugbrain.near_dup import NearDuplicateIndex
from rugbrain.result_quality import dedupe_by_event, is_publishable_news

ARTICLE = (
    "Bitcoin slips below $76,500 as U.S. strikes on Iran send oil above $93."
    " Bitcoin fell 1% since midnight as Brent jumped past $93 and Treasury yields"
    " climbed toward 4.8%."
)


def test_vector_seam_flags_and_returns_matched_key() -> None:
    index = NearDuplicateIndex(embedder=None, threshold=0.9, window=8, ttl_s=60)
    assert index.check_and_add_vector("a", [1.0, 0.0, 0.0]) == (False, 0.0, "")
    is_dup, sim, matched = index.check_and_add_vector("b", [0.99, 0.01, 0.0])
    assert is_dup and matched == "a" and sim > 0.9
    assert index.stats()["duplicates_seen"] == 1


def test_vector_seam_keeps_distinct_vectors() -> None:
    index = NearDuplicateIndex(embedder=None, threshold=0.9, window=8, ttl_s=60)
    index.check_and_add_vector("a", [1.0, 0.0])
    is_dup, _sim, matched = index.check_and_add_vector("b", [0.0, 1.0])
    assert not is_dup and matched == ""


def test_vector_seam_ignores_empty_vector() -> None:
    index = NearDuplicateIndex(embedder=None, threshold=0.9, window=8, ttl_s=60)
    assert index.check_and_add_vector("a", []) == (False, 0.0, "")


def test_is_publishable_news_rejects_untagged_css() -> None:
    """The old local marker list only knew ``<style>``; CSS alone slipped past."""
    item = {
        "content": (
            "@font-face {font-family:'Archivo';src:url('/a.woff2')}"
            " section#section-mvtsflo { width: 980px; } .wrap { display: flex; }"
        )
    }
    assert not is_publishable_news(item)


def test_is_publishable_news_keeps_article() -> None:
    assert is_publishable_news({"content": ARTICLE})


def test_dedupe_by_event_collapses_copies_and_lists_sources() -> None:
    rows = [
        {
            "content": ARTICLE,
            "metadata": {"title": "Bitcoin slips", "source": "coindesk", "quality_score": 70},
        },
        {
            "content": ARTICLE + " Updated.",
            "metadata": {"title": "Bitcoin slips", "source": "theblock", "quality_score": 80},
        },
        {
            "content": "Solana fees spike to a record as memecoin volume returns to the chain",
            "metadata": {"title": "Solana fees spike", "source": "decrypt", "quality_score": 60},
        },
    ]
    out = dedupe_by_event(rows)
    assert len(out) == 2
    bitcoin = next(r for r in out if "Bitcoin" in r["metadata"]["title"])
    assert bitcoin["copy_count"] == 2
    assert bitcoin["sources"] == ["coindesk", "theblock"]
    assert bitcoin["metadata"]["quality_score"] == 80
    assert bitcoin["event_id"].startswith("ev_")


def test_dedupe_by_event_uses_stamped_event_id() -> None:
    rows = [
        {"content": "one", "metadata": {"title": "A story", "event_id": "ev_0123456789abcdef"}},
        {
            "content": "two differs",
            "metadata": {"title": "Totally else", "event_id": "ev_0123456789abcdef"},
        },
    ]
    out = dedupe_by_event(rows)
    assert len(out) == 1
    assert out[0]["event_id"] == "ev_0123456789abcdef"


@pytest.mark.parametrize("count", [1, 3])
def test_dedupe_by_event_preserves_order(count: int) -> None:
    rows = [{"content": f"story {i}", "metadata": {"title": f"title {i}"}} for i in range(count)]
    assert len(dedupe_by_event(rows)) == count
