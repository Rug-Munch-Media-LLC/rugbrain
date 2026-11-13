# Embedding & Reranking Stack — the one configuration reference

> **The one doc** for how rugbrain embeds and reranks, and how that differs from
> the memory stores. Verified against the running services **2026-11-12**.
> If code and this doc disagree, fix the code — but check here first, because
> three separate drifts in this area came from a doc that outlived its service.

## The single fact that causes most confusion

**There are two vector widths in the fleet, and they are not interchangeable.**

| Store | Model | Dim | Serves |
|---|---|---|---|
| **Corpus / RAG** | `Qwen/Qwen3-Embedding-8B` | **4096** | rugbrain search, context-crypto, all `*_8b` collections |
| **Memory** | `Qwen/Qwen3-Embedding-0.6B` | **1024** | supermemory, graphiti |

Same family, different width. A 0.6B/1024 query against a 4096 corpus returns
confident garbage — the widths are not a cheaper version of each other, they are
different vector spaces. Every collection's width is checkable and must be:

```bash
curl -s http://127.0.0.1:6334/collections/<name> \
  | python3 -c "import json,sys;print(json.load(sys.stdin)['result']['config']['params']['vectors'])"
```

Measured 2026-11-12: `wallet_profiles_8b` 4096, `master_skills_8b` 4096,
`codebase_reference_v2_8b` 4096; supermemory reports
`SUPERMEMORY_EMBEDDING_DIMENSIONS=1024` with `Qwen/Qwen3-Embedding-0.6B`.

## Live lanes (as measured, not as remembered)

| Lane | Endpoint | Model | Dim | Status 2026-11-12 |
|---|---|---|---|---|
| Corpus embed (hosted) | `api.siliconflow.com` | `Qwen3-Embedding-8B` | 4096 | **primary** |
| Corpus embed (local) | `:8004` | Qwen3-Embedding-8B | 4096 | **DOWN** — do not assume it |
| Memory embed | `:8024` | `Qwen3-Embedding-0.6B` | 1024 | live, warm |
| Memory rerank | `:8030` | `Qwen3-Reranker-0.6B` | scores | live, warm |
| Corpus rerank (hosted) | `api.siliconflow.com/v1/rerank` | `Qwen3-Reranker-8B` | scores | **primary** |
| Legacy rerank | `:8003` | — | — | **retired, port dead** |

`:8024` and `:8030` belong to the **memory** stack. They are live and healthy —
they are simply not a corpus lane, and pointing corpus traffic at them is the
error this doc exists to prevent.

## Rerank chain

Corpus rerank is **hosted 8B first, local 0.6B last**, in this order:

```
siliconflow 8B → openrouter 8B → openrouter2 8B → deepinfra 8B → :8030 (0.6B, degraded)
```

Provider order and credentials: `src/rugbrain/rerank_lanes.py` (`_PROVIDERS`),
each with its own key file. The local 0.6B rung is a **degraded fallback only**:
unranked results beat no results, and the returned lane label says which rung
answered (`search/rerank.py` publishes it), so a 0.6B answer is never presented
as an 8B one.

Config that controls it (`.env.rag`):

| Key | Meaning |
|---|---|
| `RERANK_HOSTED` | `1` enables the hosted 8B chain. `0` leaves only the local head. |
| `RERANKER_URL` | corpus rerank endpoint (hosted) |
| `RERANK_MODEL_ID` | `Qwen/Qwen3-Reranker-8B` |
| `RERANK_FAST_URL` | the local 0.6B degraded rung |
| `RERANKER_TIMEOUT` / `RERANK_CALL_TIMEOUT` | caller-side caps |

**Historical failure, recorded because it recurred (2026-11-12):**
`RERANK_HOSTED=0` combined with `RERANKER_URL=http://…:8030/v1/rerank` meant the
only rung corpus search could reach was the 0.6B **memory** head. Nothing failed
loudly — reranking worked, at the wrong model. Both values are now hosted-8B
primary with the 0.6B rung explicitly last.

## Embed chain

`RAG_EMBED_BACKEND=auto` walks the chain and the width guard refuses a mismatch
rather than mixing spaces. `EMBED_PROVIDER` must **not** be `local`/`int`:
`startup_checks.assert_runtime_config` refuses to boot on those values, and a
compose default of `local` is how a stale image ran for a week against a
config the code had already rejected.

Endpoints are owned by the **deployment** (`.env.rag`), not by compose defaults.
A compose default naming one listener is how a dead port becomes a silent hang
instead of a visible config error.

## Local-only mode

Supermemory and graphiti are fully local: `:8024` (embed) and `:8030` (rerank),
1024-d, no cloud call. That is deliberate — memory holds agent notes, not corpus
content, and it must work when the box is offline. Do not "upgrade" them to 8B:
supermemory's pgvector HNSW index caps at 2000d.

## What is NOT true (and was in earlier revisions of this page)

- ~~2560 dims~~ — no collection is 2560; the corpus is 4096. The 2560 figure
  came from a retired 4B lane and was repeated for months.
- ~~`:8004` is the working local default~~ — measured DOWN on 2026-11-12.
- ~~`:8003` deep rerank~~ — retired, port dead.
- ~~"fast tier" `:8007`/`:8008`~~ — both retired.
- ~~BGE-M3 anywhere~~ — never existed in this stack.
- ~~`rerank-8b` LiteLLM alias~~ — not routable via `/v1/rerank`; call
  `siliconflow/Qwen/Qwen3-Reranker-8B` explicitly.

## Verifying the live state

```bash
# corpus lane, with the dim it actually answered in
python3 -c "from rugbrain.entity_query import *"   # no; use the MCP tool:
# context-crypto embed_status  -> {lanes:{corpus:{dim:4096},memory:{dim:1024}}}
```

`embed_status` is the authority: it reports the lane that **answered**, the
measured dim, and the expected dim side by side. A doc that disagrees with it is
wrong.
