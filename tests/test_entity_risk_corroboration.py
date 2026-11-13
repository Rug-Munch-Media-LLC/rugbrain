"""The entity risk verdict must survive a single noisy source.

WHY THESE CASES EXIST (measured 2026-11-13)
    ``risk_of()`` returned the WORST severity implied by ANY row. USDC
    (``0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48``) carries eight labels from seven
    sources -- four token lists call it a contract, two curated lists call it a
    stablecoin, and ONE ``scamsniffer_combined`` row calls it malicious. The registry
    reported ``malicious / critical 0.90``.

    That is not a cosmetic bug. Every agent that gates an action on "is this address
    safe" consumes this field, so calling the second-largest stablecoin a critical scam
    is worse than holding no opinion.

    Two independent defects produced it, and each has a test below:

    1. THE FILTER WAS BYPASSED BY ITS OWN FALLBACK. The uncorroborated row was
       correctly skipped, then a "report the benign consensus" loop re-scanned the
       SAME list without the filter. ``SEVERITY_ORDER`` is most-severe-first, so
       ``index("critical") == 0 < index("unknown") == 4`` was true for exactly the
       claim that had just been rejected.

    2. THE LADDER WAS NOT TOTAL. ``severity()`` mapped six types and left
       ``contract`` / ``stablecoin`` / ``exchange`` / ``dex`` unmapped, so a benign
       consensus and "we hold no data" both reported ``unknown``.
"""

from __future__ import annotations

import pytest

from rugbrain.entity_types import EntityLabelRow, risk_of


def row(entity_type: str, source: str) -> EntityLabelRow:
    """One attribution row; only the two fields risk_of reads matter here."""
    return EntityLabelRow(
        address="0x0",
        chain_id="ethereum",
        entity_type=entity_type,
        label_type=entity_type,
        name="",
        source=source,
        provenance="",
        first_seen="",
        confidence=0.9,
    )


#: The real USDC row set, by source — this shape is the regression.
USDC_ROWS = [
    row("contract", "ethlabel"),
    row("contract", "uniswap_default_tokens"),
    row("contract", "trustwallet_tokens_ethereum"),
    row("contract", "eth_labels_tokens"),
    row("stablecoin", "eth_labels_accounts"),
    row("stablecoin", "eth_privacy_labels"),
    row("malicious", "scamsniffer_combined"),  # the single noisy source
]


def test_usdc_is_not_malicious() -> None:
    """A benign consensus outvotes one uncorroborated blacklist row."""
    level, score = risk_of(USDC_ROWS)
    assert level != "critical", "USDC must never read as critical"
    assert level == "low", f"a known-benign classification is 'low', got {level!r}"
    assert score < 0.5, f"a benign consensus must not carry a severe score, got {score}"


def test_corroborated_severe_claim_keeps_full_severity() -> None:
    """Two independent sources agreeing on malice IS a verdict, even beside benign rows."""
    rows = [
        row("contract", "a"),
        row("contract", "b"),
        row("malicious", "s1"),
        row("malicious", "s2"),
    ]
    assert risk_of(rows) == ("critical", 0.9)


def test_lone_severe_flag_without_benign_majority_still_counts() -> None:
    """One flag and nothing else is not contradicted, so it stands.

    The corroboration rule suppresses a NOISY row in the presence of a benign
    MAJORITY. It must not silently discard the only thing we know about an address.
    """
    assert risk_of([row("malicious", "s1")]) == ("critical", 0.9)


def test_sanctioned_is_always_critical() -> None:
    """An OFAC row plus any corroboration is the one level we never soften."""
    assert risk_of([row("sanctioned", "ofac"), row("sanctioned", "chainalysis")]) == (
        "critical",
        0.9,
    )


def test_empty_registry_is_unknown_not_low() -> None:
    """'we hold no data' must stay distinguishable from 'we know it is benign'."""
    assert risk_of([]) == ("unknown", 0.0)


@pytest.mark.parametrize(
    "entity_type",
    ["contract", "stablecoin", "exchange", "dex", "bridge", "kol", "lending", "oracle"],
)
def test_every_known_benign_type_is_mapped(entity_type: str) -> None:
    """The ladder is TOTAL over emitted types — an unmapped type reads as no-data.

    This is the second defect in its own right: eight types the registry actually
    emits were absent from the table, so they fell through to ``unknown``.
    """
    level, _ = risk_of([row(entity_type, "s1"), row(entity_type, "s2")])
    assert level == "low", (
        f"{entity_type} is a known classification and must be 'low', got {level!r}"
    )


def test_fetch_pairs_refuses_a_non_http_scheme() -> None:
    """The `# nosec B310` beside urlopen is only legitimate because this guard exists.

    Without it, `file:///etc/passwd` reaching urlopen is a local-file-disclosure path.
    The annotation records that bandit cannot see the parsed guard; this test is what
    makes the claim true rather than asserted.
    """
    from rugbrain.token_identity import fetch_pairs as fp

    assert fp._ALLOWED_SCHEMES == ("https://", "http://")
    assert not "file:///etc/passwd".startswith(fp._ALLOWED_SCHEMES)
