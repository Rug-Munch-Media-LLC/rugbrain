"""Gate, dedupe and event-identity contracts (measured against live samples)."""

from __future__ import annotations

import pytest

from rugbrain.news_content_gate import assess_content
from rugbrain.news_dedupe import (
    CONFIRM_COSINE,
    MinHashLSH,
    cosine,
    minhash_signature,
    normalize_for_dedupe,
    shingles,
)
from rugbrain.news_event_id import event_id_for, is_event_id

# Real chrome captured from news_v2_8b on 2026-10-29 (the rows a limit=50
# rugbrain_news query returned as "news").
CHROME = [
    "@font-face {font-family:'Archivo';src:url('/fonts/archivo.woff2') format('woff2');}"
    ' section#section-mvtsflo { width: 980px; } [data-section="wrap"] { z-index: 2; }',
    '404: Not found svg>path]:fill-black" aria-label="Go to homepage">'
    " astro-island,astro-slot,astro-static-slot{display:contents}"
    " (()=>{var e=async t=>{await(await t())()};(self.Astro||(self.Astro={})).l",
    "Skip to content Menu Sign in Coin Prices BTC $77,249.00 0.70% ETH $2,514.34 2.75%"
    " BNB $727.55 2.36% XRP $1.36 1.51% USDC $0.999895 -0.01% SOL $102.09 3.55%"
    " TRX $0.29 0.42% DOGE $0.15 1.03% ADA $0.61 0.88%",
    "$0.528297 0.22% STRCX $106.19 0.85% VSN $0.04126195 0.23% BTSE $0.942341 3.12%"
    " SHFL $0.319747 1.18% NEO $2.14 1.88% GUSD $0.998631 0.06% LAPTOP $0.41441 -18.20%"
    " DRV $0.1488 1.57% XEC $0.00000737 3.29% CHZ $0.01407209 3.12%",
]

# Real articles the SAME corpus returned — the false positives each rejected
# rule produced before it was measured.
ARTICLES = [
    "Strategy buys 950 Bitcoin for $76M, repurchases $174M in STRC."
    " Strategy bought 950 Bitcoin for $75.7 million after a string of purchases"
    " that took its holdings past 845,050 BTC, the company said on Monday.",
    "SEC Clears Tokenized Stocks To Trade Onchain As CFTC Widens Software Relief"
    " The Securities and Exchange Commission issued a five-year conditional"
    " exemption on Thursday letting tokenized National Market System stock trade"
    " on permissioned automated market makers",
    "#687: How Fiat Money Exploits the Working Class with Erik Cason <p>Marty sits"
    " down with Erik Cason to discuss the dangers of centralized AI systems, the"
    " need for decentralized technology, and Bitcoin as a tool against fiat"
    " exploitation.</p>",
]


@pytest.mark.parametrize("text", CHROME)
def test_gate_rejects_page_chrome(text: str) -> None:
    verdict = assess_content(text)
    assert not verdict.ok, verdict
    assert verdict.reason


@pytest.mark.parametrize("text", ARTICLES)
def test_gate_keeps_real_articles(text: str) -> None:
    verdict = assess_content(text)
    assert verdict.ok, verdict


def test_gate_reports_why() -> None:
    assert assess_content("").reason == "empty"
    assert assess_content("short blurb").reason == "under_prose_floor"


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
