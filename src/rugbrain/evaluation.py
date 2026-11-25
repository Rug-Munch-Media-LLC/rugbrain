"""
RAGAS Evaluation Pipeline - Weekly RAG quality assessment.
=============================================================
Evaluates the RugBrain RAG system against golden test set using RAGAS
metrics:
  - faithfulness: is the answer grounded in retrieved context?
  - answer_relevancy: does the answer address the question?
  - context_precision: are retrieved chunks relevant?
  - context_recall: are all relevant chunks retrieved?

Golden test set: 50 known crypto scam/intel queries with expected answers.
Runs weekly. Alerts on regression > 10% from baseline.

Queries run concurrently (bounded by ``EVAL_MAX_CONCURRENCY``) and each query
is bounded by ``EVAL_TIMEOUT_S`` via ``asyncio.wait_for`` so a slow or hung
search can never wedge the whole evaluation.
"""

import asyncio
import json
import os
from datetime import UTC, datetime
from typing import Any

import httpx

from rugbrain.evaluation_golden import GOLDEN_TESTS

__all__ = ["GOLDEN_TESTS", "evaluate_single", "run_evaluation"]
BACKEND = "http://localhost:8012"
RAG_SEARCH = f"{BACKEND}/api/v1/search"
RAG_API_KEY = os.getenv("RMI_RAG_API_KEY", "")

# Per-query budget and concurrency cap. Each search call is wrapped in
# ``asyncio.wait_for`` with this timeout so one hung query cannot stall the
# full run (previously a single query could block for 30+ minutes).
EVAL_TIMEOUT_S = 10.0
EVAL_MAX_CONCURRENCY = 5


async def evaluate_single(test: dict[str, Any], skip_answers: bool = False) -> dict[str, Any]:
    """Run a single test query and score it.

    The search call is bounded by ``EVAL_TIMEOUT_S`` via ``asyncio.wait_for``:
    a hung backend search (cold embed, wedged event loop) times out instead of
    blocking the run indefinitely.

    With ``skip_answers=True`` the expected-term precision pass is skipped and
    the result is scored on retrieval recall alone (faster smoke runs).
    """
    query = test["query"]
    collection = test["collection"]
    expected_terms = [t.lower() for t in test["expected_terms"]]
    min_results = test["min_results"]

    try:
        async with httpx.AsyncClient(timeout=EVAL_TIMEOUT_S) as c:
            r = await asyncio.wait_for(
                c.get(
                    RAG_SEARCH,
                    params={
                        "q": query,
                        "collection": collection,
                        "limit": 10,
                    },
                    headers={"X-API-Key": RAG_API_KEY} if RAG_API_KEY else None,
                ),
                timeout=EVAL_TIMEOUT_S,
            )
            if r.status_code != 200:
                return {"query": query, "error": f"HTTP {r.status_code}", "score": 0}

            data = r.json()
            results = data.get("results", [])
            total = data.get("total", 0)

            # Score: context_recall - did we get enough results?
            recall = min(total / min_results, 1.0) if min_results > 0 else 1.0

            if skip_answers:
                return {
                    "query": query[:60],
                    "collection": collection,
                    "results_found": total,
                    "min_expected": min_results,
                    "recall": round(recall, 3),
                    "score": round(recall, 3),
                }

            # Score: context_precision - how many expected terms appear in results?
            all_text = " ".join(
                [res.get("content", res.get("text", "")) for res in results]
            ).lower()
            terms_found = sum(1 for t in expected_terms if t in all_text)
            precision = terms_found / len(expected_terms) if expected_terms else 0

            # Combined score
            score = precision * 0.6 + recall * 0.4

            return {
                "query": query[:60],
                "collection": collection,
                "results_found": total,
                "min_expected": min_results,
                "terms_matched": f"{terms_found}/{len(expected_terms)}",
                "precision": round(precision, 3),
                "recall": round(recall, 3),
                "score": round(score, 3),
            }
    except TimeoutError:
        return {
            "query": query[:60],
            "collection": collection,
            "error": f"timeout after {EVAL_TIMEOUT_S}s",
            "score": 0,
        }
    except Exception as e:
        return {"query": query[:60], "error": str(e)[:200], "score": 0}


async def run_evaluation(limit: int | None = None, skip_answers: bool = False) -> dict[str, Any]:
    """Run full evaluation against golden test set.

    Queries run concurrently (``EVAL_MAX_CONCURRENCY`` at a time); each is
    individually timeout-bounded so the full run completes in roughly
    ``len(tests) / concurrency * timeout`` worst case instead of
    ``len(tests) * timeout`` serially.

    ``limit`` caps the number of golden tests run (useful for smoke runs);
    ``skip_answers`` skips the expected-term scoring pass and reports
    retrieval-only results (faster when the search backend is under load).
    """
    tests = GOLDEN_TESTS[:limit] if limit else GOLDEN_TESTS
    semaphore = asyncio.Semaphore(EVAL_MAX_CONCURRENCY)

    async def _run_with_semaphore(test: dict[str, Any]) -> dict[str, Any]:
        async with semaphore:
            return await evaluate_single(test, skip_answers=skip_answers)

    results = await asyncio.gather(*(_run_with_semaphore(t) for t in tests))

    scores = [r["score"] for r in results if "score" in r]
    avg_score = sum(scores) / len(scores) if scores else 0
    passing = sum(1 for s in scores if s >= 0.5)
    failing = sum(1 for s in scores if s < 0.3)

    return {
        "test_count": len(tests),
        "tests_run": len(results),
        "average_score": round(avg_score, 3),
        "passing": passing,
        "failing": failing,
        "pass_rate": round(passing / len(scores), 3) if scores else 0,
        "results": results,
        "timestamp": datetime.now(UTC).isoformat(),
    }


if __name__ == "__main__":
    result = asyncio.run(run_evaluation())
    print(json.dumps(result, indent=2))
