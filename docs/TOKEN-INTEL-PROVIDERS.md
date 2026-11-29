---
title: "TOKEN-INTEL — which provider data we actually consume, and where gmgn/dextools add value"
type: reference
status: canonical
owner: Rug Munch Media LLC Engineering
last_updated: 2026-11-29
---

# Token intel — measured provider usage, and the real gap

The question: *"we can apply dexscreener or dextools or gmgn to our scanner or to rugbrain
RAG so we have complete awareness of all token launches, buy/sell information — seems
like rugbrain would be the likely candidate."*

Measured before answering, because the answer is not what the file names suggest.

## What the scanner ACTUALLY consumes (2026-11-29)

| provider | how | where |
|---|---|---|
| **dexscreener** | **live API** `api.dexscreener.com/latest/dex/tokens/{token}` | `enrichment/market.py:21` |
| **helius** | live RPC | `forensics/` |
| **rugcheck** | live API `api.rugcheck.xyz` | `forensics/` |
| **birdeye** | 9 references | `enrichment/` |
| **coingecko** | 17 references | `enrichment/` |
| **gmgn** | **LINKS ONLY** — `referrals_gmgn.py` builds `gmgn.ai/{chain}/token/...` | not a data source |
| **dextools** | **LINKS ONLY** — `cross_links.py` builds explorer URLs | not a data source |
| **birdeye-mcp / dextools-mcp** | **zero references** | not used by scanner or rugbrain |

So two of the four you named are already live data. The genuine gaps are **gmgn** and
**dextools**, and they are not the same kind of gap.

## Where each one actually belongs

### gmgn → rugbrain, as a CORPUS, not a live call

gmgn's value is not a single token lookup — the scanner already has dexscreener for spot
price, liquidity, volume and socials. gmgn's value is **launch-level and wallet-level
narrative**: what is bonding, what KOLs are buying, who is calling a token and when.

That is a **historical** dataset, and historical is what a RAG corpus is for. It belongs
in rugbrain's ingest path — which already has `fetch_gmgn_docs.py` and
`ingest_gmgn_docs.py` for gmgn's DOCS, so the plumbing exists and the next step is the
same path with DATA instead of docs:

    trend / new / about-to-bond  -> a time series row per token per sweep
    smart-money + KOL trades     -> who bought, when, at what market cap
    call-outs                    -> the call price, the multiplier since

The scanner should NOT call gmgn per scan. A per-token call adds latency to a
user-facing scan for data the user did not ask about; a sweep that lands in the corpus
answers "what launched today" across every token at once, which is a question the
scanner cannot answer at all today.

### dextools → the scanner's second opinion, conditionally

dextools and dexscreener answer the same question (pairs, liquidity, price). A second
source is only worth its latency where the first can be wrong: a token dexscreener
indexes thinly or not at all. So the rule is a **fallback, not a parallel call** — if
`fetch_market` returns no pair or a pair with zero liquidity, ask dextools before
concluding "no market".

### birdeye-mcp → not a scanner concern

Birdeye is already called directly (9 references). Routing it through MCP would add a hop
to a hot path for no gain. Its MCP belongs to AGENT workflows — an analyst asking "what
does birdeye say about this wallet" — not to the scanner's enrichment loop.

## What this means for the build

1. **Do not add gmgn or dextools to the scanner's per-token path.** The scanner is a
   latency-sensitive user surface; both are better served elsewhere.
2. **gmgn belongs in rugbrain's ingest**, as a scheduled sweep into the corpus, reusing
   the existing `fetch_gmgn_*` / `ingest_gmgn_*` modules. That turns "what is launching"
   from an unanswerable question into a corpus query.
3. **dextools belongs as a fallback** in `enrichment/market.py`, behind the existing
   "no pair found" branch.
4. **The MCPs are for agents, the APIs are for services.** The scanner calling HTTP
   directly is correct and should stay; an MCP call in a request path trades a direct
   HTTP hop for a gateway hop.

## The rule this establishes

**A provider belongs where its SHAPE of data is the answer.** Spot price for a scanned
token is a request-shaped question and belongs in the request path. "What launched in the
last hour and who bought it" is a corpus-shaped question and belongs in RAG. Applying a
provider everywhere because it exists is how a system acquires latency nobody asked for.
