# CONTENT-PATHWAY-INTENT — the autonomous content pipeline

**Status:** canonical (intent) · **Owner:** Rug Munch Media LLC Engineering
**Date:** 2026-11-21 · **Scope:** rugbrain content pipeline, all outbound surfaces

---

## 1 · The one paragraph

Every source we can reach — DataBus, Telegram (public + private), X, RSS, on-chain,
research — lands in one pool. One ranking brain scores every item for editorial
value, dedupes it across sources, and routes it to the surface that fits: the
**feed page** (our X), the **main Telegram channel** (@cryptorugmuncher), the
**tier channels** (alerts/whales/alpha/news), the **blog** (product news), or the
**newsletter**. Nothing is published that did not earn its slot by score. Every
published item carries a source citation, an image chosen for its tier and story
type, and commentary written at a professional editorial standard — never bot
prose.

---

## 2 · The surfaces and what belongs on each

| surface | what it is | what goes on it | voice |
|---|---|---|---|
| **`/feed`** | X-clone microblog, self-hosted | short-form takes, links, reactions, threads — the *conversation* layer | first person, punchy, native to the format |
| **`@cryptorugmuncher`** (TG main) | the flagship channel | the single best crypto story of the moment + intelligent commentary | publication-grade analysis |
| **alerts** (TG) | urgent tier (value ≥ 0.85) | exploits, drains, hacks, critical warnings — max 2/day | terse, factual, immediate |
| **whales** (TG) | on-chain tier (≥0.62 + magnitude ≥0.50) | large transfers, unlock, treasury moves | data-forward, what it means |
| **alpha** (TG) | research tier (≥0.62) | deep dives, analysis, threads worth reading | analytical, sourced |
| **news** (TG) | news tier (≥0.55) | market-moving headlines, max 6/day | neutral wire copy + one line of why it matters |
| **`rugmunch.io/blog`** | Ghost blog | **product announcements about Rug Munch Intelligence** — releases, features, milestones. NOT news. | company voice, confident |
| **newsletter** | Ghost/newsletter | weekly digest of the best of the feed + blog | editor's letter |

**Hard rule:** the blog is not a second news site. News goes to feed/news channels;
the blog carries *us* — what we shipped, what it does, why it exists.

---

## 3 · The pipeline stages (and who owns each)

```
collect → dedupe → score → rerank → route → write → image → publish → deliver
```

| stage | module | responsibility |
|---|---|---|
| collect | `content_candidates.recent_stories` | vector-pull from `news_v2`, `social_intel`, `research_v2`, `news_articles` + DataBus + X lane |
| dedupe | `content_dedupe` + `content_dedupe_layers` | collapse near-identical stories across sources; one representative keeps `also_seen_in` |
| score | `content_value.score_candidate` | 0..1 explainable value: novelty .22, source_diversity, onchain_magnitude, recency, citation_strength, reader_interest_prior, minus dedupe penalty |
| rerank | `content_rerank.rerank_stories` | cross-encoder editorial relevance. **Hosted 8B first** (SiliconFlow → OpenRouter → DeepInfra), local `:8030` 0.6B degraded fallback, retrieval order last |
| route | `content_routing.route_item` + `content_gate.decide` | tier ladder: urgent .85 / lead .70 / whales .62+magnitude / alpha .62 / news .55 / site .35 |
| write | `content_engine.write_post` | LLM commentary at editorial standard; deterministic renderer is the degraded fallback |
| image | `content_image.pick` | choose the right image for the tier + story type (see §5) |
| publish | `daily_rug_ghost_client` | Ghost upsert by slug (idempotent) |
| deliver | `content_daily.delivery` | one HTTP call to the channel bridge with text + image + idempotency key |

Every stage **fails open and says so** (`rerank_method`, `rerank_reason`, `lane`).
A dead lane degrades the output quality, never empties the run and never lies about
which lane produced the result.

---

## 4 · The ranking brain — what makes "the cream rise"

`score_candidate` is the single authority. It is **explainable**: every point is
attributable to a named component with a weight, so a story's score can be defended.

Weights live in `content_value.WEIGHTS`; the contract is that they are
**operator-only, runtime-injected, and never committed**. Changing a weight to make
one story win is the violation; changing it because the component proved
miscalibrated is the job.

Rerank is the *ordering* pass, not the *worth* pass. A story must clear
`content_gate` to broadcast at all. Rerank decides which of the survivors leads.

**Measured contract (EMBEDDING-CONTRACT.md):** corpus rerank is
`Qwen3-Reranker-8B` **hosted first**; `:8003` is **retired (port dead)**;
`:8030` is the 0.6B degraded fallback only. A 0.6B score is never presented as 8B.

---

## 5 · Images — the asset library and how one is chosen

Not every post needs an image. The rule is **tier × story-type**, not "always attach
a card".

| situation | image |
|---|---|
| story carries a real `og:image` | **use it** (original image, credited) |
| breaking/exploit (alerts) | `breaking-news` card |
| morning/midday/evening edition lead | `morning-rug` / edition card |
| on-chain whale alert | `whale-alert` card |
| product announcement (blog) | `rmi-logo` or product screenshot |
| plain news item, no strong visual | **no image** — text post |
| site default og:image only | **no image** (never ship a generic card) |

Asset library lives in one place — `rugmunch-content-assets` (canonical, versioned):
each asset is `{id, path, alt, credit, tiers[], story_types[], width, height}`.
New assets are added by dropping a file + one manifest entry; the picker reads the
manifest, so no code changes to add a graphic.

Thumbnails for *external* stories are extracted at collect time (og:image →
twitter:image → article first-image) and stored on the story, so a rerank/scoring
change never re-fetches.

---

## 6 · Sources — everything we can reach

| source | how | notes |
|---|---|---|
| Telegram public | `t.me/s/<channel>` — **accountless** | ban-proof, no session |
| Telegram private | MTProto — **dedicated burner account only** | never the main account |
| X / Twitter | xsession lane + firehose | `metadata.category` filter for the X lane |
| DataBus | provider rotation | chain/market/news providers |
| RSS / web | crawler + opengraph extraction | thumbnails come from here |
| on-chain | ClickHouse + B2 archive | magnitude feeds `onchain_magnitude` |

**Telegram safety rule:** `cryptorugmunch` is **never** used for ingestion — only
for posting via the bot token. Ingestion runs on `t.me/s/` (accountless) or a
dedicated burner. If a burner is unavailable, MTProto ingestion stays **off**; the
accountless path still covers every public channel.

---

## 7 · What good looks like (acceptance)

- [ ] `cream_of_the_crop` produces ≥1 broadcastable pick per edition from a live pool
- [ ] rerank reports `hosted:siliconflow` (not `none`, not `local-8003`)
- [ ] every published item has a `url` + source citation
- [ ] every published item's image is either a real story image or a tier-correct card — never the site default
- [ ] blog posts are product announcements only
- [ ] feed page renders the same ranked pool as the main TG channel
- [ ] no bot prose: `content_style_lint` passes on every edition

---

## 8 · Where the detail lives

`CONTENT-PIPELINE.md` (mechanics) · `CONTENT-ROUTING.md` (tiers) ·
`CONTENT-STYLE.md` (voice) · `fleet/EMBEDDING-CONTRACT.md` (lanes) ·
`ADR-ingest-architecture.md` (why this shape)