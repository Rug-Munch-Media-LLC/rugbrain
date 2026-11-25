"""The golden test set for the RAG evaluation pipeline.

Kept separate from :mod:`rugbrain.evaluation` because it is DATA: a reviewed
list of queries with the terms a correct answer must contain. Mixing 20 records
of it into the pipeline module made that module 472 lines and buried the actual
evaluation logic, so the two are split by what changes: this file changes when
the golden set is revised, the pipeline when the scoring does.

Every entry is ``{"query", "collection", "expected_terms", "min_results"}``.
``expected_terms`` are substring checks, so they are the ground truth for both
retrieval quality and answer faithfulness.
"""

from __future__ import annotations

from typing import Any

from rugbrain._seam_signals import signals as _priv_signals

# ═══════════════════════════════════════════════════
# GOLDEN TEST SET - 20 queries with expected answers
# ═══════════════════════════════════════════════════
GOLDEN_TESTS: list[dict[str, Any]] = [
    {
        "query": "What are the most common DeFi hack techniques?",
        "collection": "hacks_v2",
        "expected_terms": [
            "private key",
            "flash loan",
            "oracle manipulation",
            "reentrancy",
            "access control",
            "supply chain",
        ],
        "min_results": 3,
    },
    {
        "query": "How much was stolen in the Bybit hack?",
        "collection": "hacks_v2",
        "expected_terms": ["bybit", "1.4", "billion", "1.46"],
        "min_results": 1,
    },
    {
        "query": "What is a honeypot scam in crypto?",
        "collection": "scam_intel_v2",
        "expected_terms": ["honeypot", "sell", "restriction", "cannot sell", "maxTx"],
        "min_results": 2,
    },
    {
        "query": "What are the signs of a rug pull?",
        "collection": "scam_intel_v2",
        "expected_terms": ["liquidity", "remove", "lp", "supply", "concentration", "fresh wallet"],
        "min_results": 2,
    },
    {
        "query": "How do crypto money launderers operate?",
        "collection": "threat_intel_v2",
        "expected_terms": ["chain hopping", "mixer", "peel chain", "cex", "cross chain"],
        "min_results": 2,
    },
    {
        "query": "What did the Chainalysis 2025 crime report find?",
        "collection": "news_v2",
        "expected_terms": ["40.9", "billion", "illicit", "stablecoin", "63%", "stolen"],
        "min_results": 1,
    },
    {
        "query": "What are the top smart contract vulnerabilities?",
        "collection": "threat_intel_v2",
        "expected_terms": ["access control", "reentrancy", "oracle", "private key", "flash loan"],
        "min_results": 2,
    },
    {
        "query": "How much did North Korean hackers steal in 2024?",
        "collection": "news_v2",
        "expected_terms": ["north korea", "1.34", "billion", "61%"],
        "min_results": 1,
    },
    {
        "query": "What happened with the Squid Game token?",
        "collection": "scam_intel_v2",
        "expected_terms": ["squid", "game", "honeypot", "couldn't sell", "3.38"],
        "min_results": 1,
    },
    {
        "query": "What is a bundle attack in crypto?",
        "collection": "threat_intel_v2",
        "expected_terms": ["bundle", "sniper", "mempool", "same block", "coordinated"],
        "min_results": 1,
    },
    {
        "query": "How does wash trading work in crypto?",
        "collection": "threat_intel_v2",
        "expected_terms": ["wash trading", "circular", "volume", "inflation", "same entity"],
        "min_results": 1,
    },
    {
        "query": "What is the biggest DeFi hack ever?",
        "collection": "hacks_v2",
        "expected_terms": ["bybit", "ronin", "poly network", "billion"],
        "min_results": 2,
    },
    {
        "query": "What are pig butchering scams?",
        "collection": "news_v2",
        "expected_terms": ["pig butchering", "romance", "investment", "scam"],
        "min_results": 1,
    },
    {
        "query": "How do pump and dump schemes work in crypto?",
        "collection": "threat_intel_v2",
        "expected_terms": ["pump", "dump", "insider", "accumulation", "fomo", "social"],
        "min_results": 1,
    },
    {
        "query": "What did TRM Labs report about crypto crime in 2025?",
        "collection": "news_v2",
        "expected_terms": ["158", "billion", "illicit", "A7A5", "russia", "sanctions"],
        "min_results": 1,
    },
    {
        "query": "What percentage of bug bounty programs find critical bugs?",
        "collection": "threat_intel_v2",
        "expected_terms": ["93.9%", "critical", "bug bounty", "immunefi"],
        "min_results": 1,
    },
    {
        "query": "What is the SafeMoon scam?",
        "collection": "scam_intel_v2",
        "expected_terms": ["safemoon", "liquidity", "drain", "arrested", "fraud"],
        "min_results": 1,
    },
    {
        "query": "How are crypto scams using AI?",
        "collection": "news_v2",
        "expected_terms": ["AI", "deepfake", "personalized", "KYC", "bypass"],
        "min_results": 1,
    },
    {
        "query": "What is a flash loan attack?",
        "collection": "threat_intel_v2",
        "expected_terms": ["flash loan", "uncollateralized", "manipulate", "arbitrage"],
        "min_results": 1,
    },
    {
        "query": "What are the signs of a honeypot token contract?",
        "collection": "scam_intel_v2",
        "expected_terms": ["honeypot", "sell", "restriction", "maxTx", "trading", "owner"],
        "min_results": 2,
    },
    # ── Expanded tests (30 new) ──
    {
        "query": "What is the OWASP Smart Contract Top 10?",
        "collection": "threat_intel_v2",
        "expected_terms": ["access control", "business logic", "oracle", "reentrancy", "proxy"],
        "min_results": 3,
    },
    {
        "query": "How was the Ronin Bridge hacked?",
        "collection": "hacks_v2",
        "expected_terms": ["ronin", "bridge", "validator", "private key"],
        "min_results": 1,
    },
    {
        "query": "What are common smart contract audit checklist items?",
        "collection": "threat_intel_v2",
        "expected_terms": ["access control", "overflow", "reentrancy", "oracle", "validation"],
        "min_results": 2,
    },
    {
        "query": "How does a flash loan attack work?",
        "collection": "hacks_v2",
        "expected_terms": ["flash loan", "uncollateralized", "single transaction", "arbitrage"],
        "min_results": 1,
    },
    {
        "query": "What happened in the OneCoin scam?",
        "collection": "scam_intel_v2",
        "expected_terms": ["onecoin", "ponzi", "4 billion", "bitcoin"],
        "min_results": 1,
    },
    {
        "query": "What is a private key compromise attack?",
        "collection": "hacks_v2",
        "expected_terms": ["private key", "compromise", "hot wallet", "phishing"],
        "min_results": 2,
    },
    {
        "query": "How do cross-chain bridge hacks work?",
        "collection": "hacks_v2",
        "expected_terms": ["bridge", "cross chain", "validator", "message"],
        "min_results": 2,
    },
    {
        "query": "What are the top smart contract vulnerabilities in 2025?",
        "collection": "threat_intel_v2",
        "expected_terms": ["access control", "reentrancy", "oracle", "overflow", "proxy"],
        "min_results": 2,
    },
    {
        "query": "How did the Squid Game token scam work?",
        "collection": "scam_intel_v2",
        "expected_terms": ["squid", "game", "honeypot", "sell", "2,861"],
        "min_results": 1,
    },
    {
        "query": "What is a supply chain attack in crypto?",
        "collection": "threat_intel_v2",
        "expected_terms": ["supply chain", "ads", "power", "bybit", "compromise"],
        "min_results": 1,
    },
    {
        "query": "How much crypto was stolen in 2024?",
        "collection": "news_v2",
        "expected_terms": ["2.2", "billion", "stolen", "40.9"],
        "min_results": 1,
    },
    {
        "query": "What is the GMX V1 vulnerability?",
        "collection": "hacks_v2",
        "expected_terms": ["gmx", "reentrancy", "glp", "arbitrum"],
        "min_results": 1,
    },
    {
        "query": "How does Tornado Cash work in laundering?",
        "collection": "threat_intel_v2",
        "expected_terms": ["tornado", "mixer", "launder", "privacy"],
        "min_results": 1,
    },
    {
        "query": "What is an access control vulnerability?",
        "collection": "threat_intel_v2",
        "expected_terms": ["access control", "unauthorized", "privileged", "owner"],
        "min_results": 2,
    },
    {
        "query": "How did BitConnect scam investors?",
        "collection": "scam_intel_v2",
        "expected_terms": ["bitconnect", "ponzi", "40%", "2 billion"],
        "min_results": 1,
    },
    {
        "query": "What happened with the Poly Network hack?",
        "collection": "hacks_v2",
        "expected_terms": ["poly network", "610", "cross chain", "white hat"],
        "min_results": 1,
    },
    {
        "query": "How do North Korean hackers steal crypto?",
        "collection": "news_v2",
        "expected_terms": ["north korea", "lazarus", "1.34", "61%", "IT workers"],
        "min_results": 1,
    },
    {
        "query": "What is a proxy upgrade vulnerability?",
        "collection": "threat_intel_v2",
        "expected_terms": ["proxy", "upgrade", "implementation", "initialize"],
        "min_results": 1,
    },
    {
        "query": "How does the SENTINEL scanner detect scams?",
        "collection": "scam_intel_v2",
        "expected_terms": list(_priv_signals.EVALUATION_SIGNALS),
        "min_results": 1,
    },
    {
        "query": "What are common DeFi money laundering patterns?",
        "collection": "threat_intel_v2",
        "expected_terms": ["peel chain", "mixer", "chain hop", "cex"],
        "min_results": 1,
    },
    {
        "query": "How did the Euler Finance hack happen?",
        "collection": "hacks_v2",
        "expected_terms": ["euler", "flash loan", "197", "donate"],
        "min_results": 1,
    },
    {
        "query": "What percentage of stolen crypto is from private key compromises?",
        "collection": "news_v2",
        "expected_terms": ["43.8%", "private key", "stolen", "compromise"],
        "min_results": 1,
    },
    {
        "query": "How do oracle manipulation attacks work?",
        "collection": "threat_intel_v2",
        "expected_terms": ["oracle", "price", "manipulation", "flash loan", "twap"],
        "min_results": 1,
    },
    {
        "query": "What is a reentrancy attack in Solidity?",
        "collection": "threat_intel_v2",
        "expected_terms": ["reentrancy", "callback", "withdraw", "state"],
        "min_results": 1,
    },
    {
        "query": "How did SafeMoon defraud investors?",
        "collection": "scam_intel_v2",
        "expected_terms": ["safemoon", "liquidity", "drain", "arrest"],
        "min_results": 1,
    },
    {
        "query": "What are the biggest DeFi hacks by amount lost?",
        "collection": "hacks_v2",
        "expected_terms": ["bybit", "ronin", "poly", "billion", "million"],
        "min_results": 3,
    },
    {
        "query": "How does a sniper bot attack tokens at launch?",
        "collection": "threat_intel_v2",
        "expected_terms": ["sniper", "mempool", "same block", "gas"],
        "min_results": 1,
    },
    {
        "query": "What is business logic vulnerability in smart contracts?",
        "collection": "threat_intel_v2",
        "expected_terms": ["business logic", "design", "lending", "amm", "reward"],
        "min_results": 1,
    },
    {
        "query": "How did the Thodex exchange scam work?",
        "collection": "scam_intel_v2",
        "expected_terms": ["thodex", "exchange", "2 billion", "turkey"],
        "min_results": 1,
    },
    {
        "query": "What are the most exploited chains for DeFi hacks?",
        "collection": "hacks_v2",
        "expected_terms": ["ethereum", "bsc", "polygon", "arbitrum", "solana"],
        "min_results": 2,
    },
]


__all__ = ["GOLDEN_TESTS"]
