"""rugbrain_private — the method. NEVER PUBLISHED.

WHY THIS PACKAGE EXISTS (2026-11-25)
    rugbrain is listed in OPEN-CORE-POLICY.json as `public_oss`, but 15 of its
    source files carried the actual detection method:

      * tuned thresholds — near-dup 0.92, risk_score 0.30/0.10, flow_risk 0.50
      * signal vocabularies — coordinated_buy, round_numbers,
        gas_price_clustering, liquidity_removal, sequential_rug, same_deployer

    The methodology gate flagged all 44 of them and blocked every commit, which
    was CORRECT: open-core means we show how to build software and publish
    examples, not our methods and means.

    So the method moves here, and the public repo keeps only the interface it
    calls. `pyproject.toml` ships `rugbrain` and `rugbrain.*` EXPLICITLY and
    never `rugbrain_private`, so a sdist/wheel cannot carry it by accident.

CONTRACT
    * Callers in the public package import the SEAM (see `seam.py`), never a
      module in here.
    * Nothing in this package may be re-exported from `rugbrain`.
    * If the private package is absent, the seam degrades to a documented
      no-method answer rather than inventing scores.

DISTRIBUTION
    Install from the private index only. There is no public mirror, no Radicle
    or Nostr mirror, and no Codeberg copy — Codeberg forbids AI-generated
    content and is a backup site only in any case.
"""

__all__: list[str] = []
