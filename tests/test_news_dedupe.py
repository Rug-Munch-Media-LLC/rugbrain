"""MinHash-LSH recall + event identity (thresholds and stability)."""

from __future__ import annotations

import pytest

from rugbrain.news_dedupe import (
    CONFIRM_COSINE,
    MinHashLSH,
    cosine,
    minhash_signature,
    normalize_for_dedupe,
    shingles,
)
from rugbrain.news_event_id import event_id_for, is_event_id


def test_normalize_is_order_and_source_insensitive() -> None:
    a = normalize_for_dedupe("Coinbase Launches 15-Minute And Hourly Price Markets - Decrypt")
    b = normalize_for_dedupe("Coinbase launches 15-minute and hourly price markets | CoinDesk")
    assert a == b


def test_normalize_keeps_differing_numbers() -> None:
    a = normalize_for_dedupe("Strategy buys 950 Bitcoin")
    b = normalize_for_dedupe("Strategy buys 4603 Bitcoin")
    assert a != b


def test_lsh_finds_the_same_story_rewritten() -> None:
    index = MinHashLSH()
    assert (
        index.add("a", normalize_for_dedupe("Coinbase launches hourly crypto price markets")) == []
    )
    candidates = index.add("b", normalize_for_dedupe("Coinbase starts hourly crypto price markets"))
    assert "a" in candidates


def test_lsh_keeps_different_stories_apart() -> None:
    index = MinHashLSH()
    index.add("a", normalize_for_dedupe("Coinbase launches hourly crypto price markets"))
    assert index.add("b", normalize_for_dedupe("Binance delists three stablecoin pairs")) == []


def test_minhash_signature_is_stable_and_bounded() -> None:
    first = minhash_signature(shingles("bitcoin etf inflow record week"))
    assert first == minhash_signature(shingles("bitcoin etf inflow record week"))
    assert len(first) == 64


def test_confirm_threshold_is_in_the_requested_band() -> None:
    assert 0.85 <= CONFIRM_COSINE <= 0.88


def test_cosine_basic() -> None:
    assert cosine([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert cosine([], [1.0]) == 0.0


def test_event_id_is_deterministic_and_order_independent() -> None:
    one = event_id_for("Coinbase Launches 15-Minute And Hourly Crypto Price Markets")
    two = event_id_for("Hourly crypto price markets: Coinbase launches 15-minute and")
    assert one == two
    assert is_event_id(one)


def test_event_id_separates_distinct_stories() -> None:
    assert event_id_for("Coinbase launches hourly markets") != event_id_for(
        "Binance delists three stablecoin pairs"
    )


def test_event_id_empty_for_empty_title() -> None:
    assert event_id_for("") == ""
    assert not is_event_id("")
    assert not is_event_id("ev_NOTHEX")
