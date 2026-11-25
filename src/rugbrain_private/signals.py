"""Signal vocabularies. NEVER PUBLISHED.

The exact terms the pipeline treats as evidence, grouped by what they evidence.
This is the second half of the method: even with the weights, these lists are
what make detection work, because they encode what our analysts learned to look
for. Published, they read as a cheat sheet for evading us.

Lifted from the 2026-11-25 methodology-gate findings (13 signal-list hits).
Do not inline any of these back into `rugbrain/`.
"""

from __future__ import annotations

#: Coordinated-buy fingerprints: the shape of a bundle, not a single wallet.
BUNDLE_COORDINATION = (
    "coordinated_buy",
    "staggered_entry",
    "same_amount",
    "round_numbers",
    "gas_price_clustering",
)

#: Bundle-cluster phase 1 taxonomy (broad scam shapes).
BUNDLE_CLASS = ("scam", "rug", "honeypot", "wash_trade", "insider")

#: Phase 3: post-launch rug mechanics.
LIQUIDITY_PATTERNS = (
    "liquidity_removal",
    "multi_token_pattern",
    "sequential_rug",
    "same_deployer",
)

#: Phase 3: NFT-specific manipulation.
NFT_PATTERNS = ("nft_wash", "insider_trading", "pre_reveal_mints", "rarity_sniping")

#: Cross-chain correlation vocabulary.
CROSS_CHAIN_SIGNALS = ("scam", "rug", "honeypot", "phishing", "drainer")

#: Journalism / reporting vocabulary (what makes a story newsworthy as a scam).
JOURNALISM_SIGNALS = ("scam", "hack", "exploit", "theft", "drain")

#: Social sentiment: phrases that indicate rug talk rather than price talk.
SOCIAL_SENTIMENT_SIGNALS = ("rug", "honeypot", "scam", "exit scam", "pulled liquidity")

#: Evaluation vocabulary (what a ground-truth record must mention).
EVALUATION_SIGNALS = ("scam", "detect", "honeypot", "rug")

#: Contract-review signals extracted from a contract description.
CONTRACT_REVIEW_SIGNALS = (
    "contract_address",
    "guarantee_language",
    "presale_language",
    "urgency_language",
    "missing_disclosure",
)

#: Scam-knowledge ingestion: phrases that mark a message as a callout.
CALLOUT_SIGNALS = ("fraud", "call out", "callout", "expose", "rug alert")

#: Multi-chain scam ingestion vocabulary.
MULTI_CHAIN_SCAM_SIGNALS = ("phish", "hack", "exploit", "scam", "drain")

__all__ = [name for name in dir() if name.isupper()]


# --- bundle-cluster vocabularies (extracted 2026-11-25) ----------------------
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
