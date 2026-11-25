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
