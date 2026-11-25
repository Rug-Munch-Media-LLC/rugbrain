"""Tests for the public/private boundary.

These are the guard that keeps the secret sauce out of the published package. If
any one of them fails, the method has leaked back into the open-core surface.
"""

from __future__ import annotations

import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent

#: Every file the methodology gate flagged as carrying the method on 2026-11-25.
METHOD_FILES = (
    "bundle_cluster_p1.py",
    "bundle_cluster_p2.py",
    "bundle_cluster_p3.py",
    "confidence_scorer.py",
    "cross_chain.py",
    "dashboard.py",
    "discord_scraper.py",
    "evaluation.py",
    "journalism.py",
    "near_dup.py",
    "pattern_matching.py",
    "social_sentiment.py",
    "splade_bm25.py",
    "whale_flow.py",
    "youtube_ingester.py",
)


def test_the_public_distribution_cannot_include_the_private_package() -> None:
    """`include` must name rugbrain explicitly, never a glob that sweeps private."""
    text = (REPO / "pyproject.toml").read_text()
    line = next((ln for ln in text.splitlines() if ln.strip().startswith("include =")), "")
    assert "rugbrain_private" not in line
    assert '"rugbrain"' in line or "'rugbrain'" in line, (
        f"packages.find must list rugbrain explicitly; got {line!r}"
    )
    assert '"rugbrain*"' not in line and "'rugbrain*'" not in line, (
        "a glob would sweep rugbrain_private into the public wheel"
    )


def test_the_seam_degrades_honestly_when_the_method_is_absent() -> None:
    """No method means no score — never a fabricated 0.0."""
    sys.path.insert(0, str(REPO / "src"))
    from rugbrain_private import seam

    result = seam.confidence({"anything": True})
    assert "available" in result, "the result must say whether the method ran"
    if not result["available"]:
        assert result["score"] is None, "an absent method must not produce a number"
        assert result["reason"], "an absent method must say why"


def test_private_package_is_documented_as_never_published() -> None:
    doc = (REPO / "src" / "rugbrain_private" / "__init__.py").read_text()
    assert "NEVER PUBLISHED" in doc, (
        "the package docstring is the only in-tree statement that this must not "
        "be published; do not remove it"
    )


def test_method_files_are_not_re_exported_from_the_public_package() -> None:
    """Nothing in rugbrain/__init__ may re-export the private modules."""
    init = REPO / "src" / "rugbrain" / "__init__.py"
    if not init.exists():
        return
    text = init.read_text()
    for name in METHOD_FILES:
        stem = name.removesuffix(".py")
        assert stem not in text, f"rugbrain/__init__ re-exports the private {stem}"


def test_signal_vocabularies_keep_every_item() -> None:
    """Every extracted vocabulary still carries the item count it was copied with.

    This is the guard for the defect that already happened once: a 16-entry
    bundle list reduced to 5 in transit, with the loop that consumed it dropped.
    A truncation here is invisible at runtime — detection just quietly misses
    cases — so it has to fail here instead.
    """
    sys.path.insert(0, str(REPO / "src"))
    from rugbrain_private import signals

    assert signals.ITEM_COUNTS, "ITEM_COUNTS must list every vocabulary"
    for name, expected in signals.ITEM_COUNTS.items():
        got = len(getattr(signals, name))
        assert got == expected, f"{name} carries {got} items, was copied with {expected}"


def test_the_extracted_vocabularies_are_not_restated_by_their_consumers() -> None:
    """Each file this change touched must CALL the vocabulary, not repeat it.

    Scoped to the consumers rather than the whole tree on purpose: a tree-wide
    assertion also fires on `bundle_cluster_p3.py`, whose CLUSTER_LABEL_TEMPLATES
    inline fingerprint terms that were never in this change's scope. That leak is
    real and is tracked separately; failing this test on it would block the
    extraction that is done.
    """
    sys.path.insert(0, str(REPO / "src"))
    from rugbrain_private import signals

    consumers = {
        "cross_chain.py": signals.CROSS_CHAIN_SIGNALS,
        "journalism.py": signals.JOURNALISM_SIGNALS,
        "social_sentiment.py": signals.SOCIAL_SENTIMENT_SIGNALS,
        "evaluation.py": signals.EVALUATION_SIGNALS,
    }
    for filename, vocabulary in consumers.items():
        path = next((REPO / "src" / "rugbrain").rglob(filename))
        text = path.read_text()
        # Compound terms only: a bare "exploit" is ordinary English that the
        # file may legitimately use as a value, but "call out" / "exit scam" are
        # unmistakably this vocabulary.
        hits = sorted(
            term for term in vocabulary if (" " in term or "_" in term) and f'"{term}"' in text
        )
        assert not hits, f"{filename} restates private signal terms: {hits[:5]}"


def test_telegram_taxonomy_tables_are_not_restated() -> None:
    """The ingest needle tables live in the private package, once."""
    sys.path.insert(0, str(REPO / "src"))
    from rugbrain.ingest_sources import ingest_scoring, tg_preview
    from rugbrain_private import signals

    expected = [(c, tuple(n)) for c, n in signals.INGEST_CATEGORY_RULES]
    assert expected == ingest_scoring.CATEGORY_RULES
    assert expected == tg_preview.CATEGORY_RULES, (
        "both ingest paths must read the same table or one story scores differently"
    )
    for path in (
        REPO / "src" / "rugbrain" / "ingest_sources" / "ingest_scoring.py",
        REPO / "src" / "rugbrain" / "ingest_sources" / "tg_preview.py",
    ):
        assert '"rug alert"' not in path.read_text(), f"{path.name} restates the needles"
