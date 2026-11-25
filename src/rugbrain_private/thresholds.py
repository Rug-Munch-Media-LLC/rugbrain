"""Detection thresholds. NEVER PUBLISHED.

These are the tuned numeric values that make the scam-detection actually work.
They are the product. The published package imports them from here by NAME, so
the public tree shows that a threshold EXISTS without revealing what it is.

Every value was lifted from the 2026-11-25 methodology-gate findings (26
magic-threshold hits). Do not inline any of these back into `rugbrain/`.
"""

from __future__ import annotations

# --- near-duplicate detection -------------------------------------------------
#: Cosine similarity above which two reports are considered the same story.
DEFAULT_NEAR_DUP_THRESHOLD = 0.92

# --- confidence bands ---------------------------------------------------------
#: A scored claim is High / Medium / Low at these cut-offs.
CONFIDENCE_HIGH = 0.8
CONFIDENCE_MEDIUM = 0.5
CONFIDENCE_LOW = 0.2

# --- risk from fund flow ------------------------------------------------------
FLOW_RISK_HIGH = 0.5
FLOW_RISK_MEDIUM = 0.25
FLOW_RISK_LOW = 0.1

# --- discord / social ingestion ----------------------------------------------
DISCORD_RISK_FLAG = 0.3
DISCORD_RISK_WATCH = 0.1

# --- dashboard banding --------------------------------------------------------
DASHBOARD_SCORE_STRONG = 0.8
DASHBOARD_SCORE_MODERATE = 0.5

# --- bytecode / contract similarity ------------------------------------------
BYTECODE_MATCH_THRESHOLD = 0.45

# --- retention scoring --------------------------------------------------------
SPLADE_SCORE_FLOOR = 0.01

# --- youtube ingestion --------------------------------------------------------
YOUTUBE_RISK_THRESHOLD = 0.3

# --- scam_watch contract signals ---------------------------------------------
CONCENTRATION_THRESHOLD = 0.50
TAX_THRESHOLD_PCT = 10.0

# --- ingest deduplication -----------------------------------------------------
INGEST_DUP_THRESHOLD = 0.62

# --- content sentiment --------------------------------------------------------
CONTENT_SENTIMENT_THRESHOLD = 0.2
SENTIMENT_AGGREGATE_THRESHOLD = 0.15

# --- eval support -------------------------------------------------------------
EVAL_SUPPORT_THRESHOLD = 0.5

# --- scam-knowledge ingestion dedupe -----------------------------------------
KNOWLEDGE_DEDUPE_THRESHOLD = 0.95

# --- good/bad contract fixtures ----------------------------------------------
CONTRACT_FIXTURE_MIN_SEEN = 2

__all__ = [name for name in dir() if name.isupper()]

# --- scoring weights ----------------------------------------------------------
# These are the blend that turns component signals into a single score. They are
# the most valuable numbers in the product: they encode what we learned actually
# predicts a scam versus noise. Sum-to-1.0 is asserted in the public test suite,
# which is how the published tree can check them without publishing them.
WEIGHTS_CONTENT_VALUE = {
    "novelty": 0.22,
    "source_diversity": 0.14,
    "onchain_magnitude": 0.18,
    "recency": 0.16,
    "citation_strength": 0.12,
    "reader_interest_prior": 0.18,
}

WEIGHTS_NEWS_AXIS = {
    "source_credibility": 0.25,
    "factual_density": 0.15,
    "timeliness": 0.10,
    "bias": 0.15,
    "corroboration": 0.15,
    "technical_depth": 0.10,
    "source_diversity": 0.10,
}

WEIGHTS_INGESTION_QUALITY = {
    "length": 0.20,
    "structure": 0.15,
    "source_authority": 0.30,
    "uniqueness": 0.20,
    "crypto_signals": 0.15,
}

#: Fear/greed composite. Missing components renormalize the rest.
WEIGHTS_FEAR_INDEX = {
    "fng": 0.35,
    "social": 0.20,
    "onchain": 0.25,
    "news": 0.20,
}

WEIGHTS_NEWSFLOW_RANKING = {
    "source_credibility": 0.30,
    "factual_density": 0.20,
    "timeliness": 0.15,
    "story_corroboration": 0.20,
    "rerank_relevance": 0.15,
}
