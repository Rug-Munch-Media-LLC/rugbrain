"""Signal vocabularies. NEVER PUBLISHED.

The exact terms the pipeline treats as evidence, grouped by what they evidence.
This is the second half of the method: even with the weights, these lists are
what make detection work, because they encode what our analysts learned to look
for. Published, they read as a cheat sheet for evading us.

Lifted from the 2026-11-25 methodology-gate findings. Do not inline any of these
back into `rugbrain/`.

Each list is a verbatim copy of the assignment it replaced; `ITEM_COUNTS` states
how many entries each one carries, and `tests/test_open_core_boundary.py`
asserts it. That is the guard against the failure this file already suffered
once: a 16-entry list silently reduced to 5 in transit.
"""

from __future__ import annotations

# --- bundle fingerprints: the most sensitive part, what a coordinated ring looks like ---
BUNDLE_FINGERPRINT = (
    "coordinated_buy",
    "staggered_entry",
    "same_amount",
    "round_numbers",
    "gas_price_clustering",
    "mev_used",
    "jito_tip_paid",
    "flashbots_used",
    "same_dex_route",
    "same_slippage",
    "reverted_txns",
    "sandwich_pattern",
    "pump_then_dump",
    "slow_accumulation",
    "wash_trade",
    "sybil_pattern",
)

BUNDLE_CLASS_TAGS = (
    "scam",
    "rug",
    "honeypot",
    "wash_trade",
    "insider",
    "bot_farm",
    "sybil",
    "sandwich_bot",
    "mev_bot",
    "market_maker",
    "whale",
    "exchange",
    "vault",
    "bridge",
    "mixer",
    "unknown",
)

BUNDLE_COORD_TRADING = (
    "coordinated_trading",
    "pump_and_dump",
    "wash_trading",
    "insider_trading",
    "front_running",
    "sandwich_attacks",
    "arbitrage",
    "liquidation_cascade",
    "flash_loan_pattern",
    "mixer_usage",
    "tornado_cash",
    "cex_deposit_pattern",
    "dex_only",
    "nft_wash",
    "airdrop_farming",
    "sybil_attack",
    "bot_activity",
    "mev_extraction",
    "cross_chain_bridge",
    "stablecoin_only",
)

#: Phase 3: post-launch rug mechanics, and NFT-specific manipulation.
BUNDLE_LIQUIDITY = (
    "liquidity_removal",
    "multi_token_pattern",
    "sequential_rug",
    "same_deployer",
)
BUNDLE_NFT = (
    "nft_wash",
    "insider_trading",
    "pre_reveal_mints",
    "rarity_sniping",
)

# --- cross-chain risk labels (dim order is the wire layout) ---
CROSS_CHAIN_SIGNALS = (
    "scam",
    "rug",
    "honeypot",
    "phishing",
    "drainer",
    "mixer",
    "sanctioned",
    "exploiter",
    "theft",
    "ransomware",
    "wash_trade",
    "insider",
    "sybil",
    "bot",
    "impersonator",
)

# --- journalism: what makes a retrieved doc scam-related ---
JOURNALISM_SIGNALS = (
    "scam",
    "hack",
    "exploit",
    "theft",
    "drain",
    "rug",
    "fraud",
    "phish",
    "malicious",
)

# --- social sentiment: phrases that signal rug talk, not price talk ---
SOCIAL_SENTIMENT_SIGNALS = (
    "rug",
    "honeypot",
    "scam",
    "exit scam",
    "pulled liquidity",
    "can't sell",
    "cannot sell",
    "locked liquidity",
    "hacked",
    "exploit",
    "drain",
    "fake",
    "malicious",
    "phishing",
)

# --- retrieval-eval ground truth for the scanner case ---
EVALUATION_SIGNALS = (
    "scam",
    "detect",
    "honeypot",
    "rug",
)

# --- scam-watch record codes (the Signal.code contract) ---
SCAM_WATCH_SIGNAL_CODES = (
    "contract_address",
    "guarantee_language",
    "presale_language",
    "urgency_language",
    "missing_disclosure",
    "new_token",
    "holder_concentration",
    "honeypot_flags",
    "deployer_linkage",
    "bad_actor_funding",
)

# --- Telegram ingest: category -> needles (ordered, first match wins) ---
INGEST_CATEGORY_RULES = (
    (
        "scam_caller",
        (
            "scam",
            "fraud",
            "call out",
            "callout",
            "expose",
            "rug alert",
            "honeypot",
            "rugpull",
        ),
    ),
    (
        "shiller",
        (
            "shill",
            "alpha caller",
            "calls",
            "100x",
            "gem",
            "moonshot",
            "degen",
            "ape",
            "pump",
        ),
    ),
    (
        "security",
        (
            "security",
            "exploit",
            "hack",
            "certik",
            "blocksec",
            "cisa",
            "phishing",
            "audit",
        ),
    ),
    (
        "news",
        (
            "news",
            "journal",
            "times",
            "post",
            "wire",
            "daily",
            "broadcast",
            "herald",
            "media",
            "feed",
            "digest",
        ),
    ),
    (
        "data",
        (
            "data",
            "analytics",
            "onchain",
            "on-chain",
            "whale",
            "defi",
            "tvl",
            "metrics",
            "scanner",
            "tracker",
        ),
    ),
    (
        "market",
        (
            "market",
            "trading",
            "signals",
            "futures",
            "perps",
            "btc",
            "eth",
            "solana",
            "crypto",
            "coin",
            "token",
        ),
    ),
)

# --- multi-chain scam ingestion: label substrings that mark a scam row ---
MULTI_CHAIN_SCAM_SIGNALS = (
    "phish",
    "hack",
    "exploit",
    "scam",
    "drain",
    "attack",
    "heist",
    "malicious",
    "fraud",
    "rug",
    "compromis",
    "whale-alert",
)


#: Entries per vocabulary. A copy that loses items fails the boundary test.
ITEM_COUNTS = {
    "BUNDLE_FINGERPRINT": 16,
    "BUNDLE_CLASS_TAGS": 16,
    "BUNDLE_COORD_TRADING": 20,
    "BUNDLE_LIQUIDITY": 4,
    "BUNDLE_NFT": 4,
    "CROSS_CHAIN_SIGNALS": 15,
    "JOURNALISM_SIGNALS": 9,
    "SOCIAL_SENTIMENT_SIGNALS": 14,
    "EVALUATION_SIGNALS": 4,
    "SCAM_WATCH_SIGNAL_CODES": 10,
    "INGEST_CATEGORY_RULES": 6,
    "MULTI_CHAIN_SCAM_SIGNALS": 12,
}

__all__ = [name for name in dir() if name.isupper() and name != "ITEM_COUNTS"]
