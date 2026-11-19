"""Tests for b2_permanence snapshot retention/prune logic.

Covers the pure, network-free parts of the retention policy:
  - parse_snapshot_date (what object keys are prunable)
  - retention_keep_set (30 daily / 4 weekly / 12 monthly)
  - prune_snapshots safety guards (permanent bucket, floor guard)
  - dry-run default behavior (no deletion without --prune-live)

These tests are self-contained: they use a fake bucket and never touch
B2, Qdrant, or the network. Importing b2_permanence requires qdrant_client
and b2sdk — both are dev dependencies of the repo.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import b2_permanence

# ── Fixtures / fakes ───────────────────────────────────────────────────


def make_dates(start: str, end: str) -> list[str]:
    """Return daily YYYY-MM-DD strings from start (inclusive) to end (inclusive)."""
    dates: list[str] = []
    d = datetime.strptime(start, "%Y-%m-%d")
    end_dt = datetime.strptime(end, "%Y-%m-%d")
    while d <= end_dt:
        dates.append(d.strftime("%Y-%m-%d"))
        d += timedelta(days=1)
    return dates


class _FakeVersion:
    def __init__(self, file_name: str):
        self.file_name = file_name
        self.id_ = f"file_id_{file_name}"


class FakeBucket:
    #: real b2sdk Bucket exposes ``.name``; ensure_bucket matches on it
    name = "rmi-test-bucket"

    """In-memory bucket exposing just the b2sdk surface prune needs."""

    def __init__(self, keys: list[str]):
        self._keys = keys
        self.deleted: list[str] = []

    def ls(self, prefix: str, recursive: bool = True) -> Any:
        return [(_FakeVersion(k), None) for k in self._keys if k.startswith(prefix)]

    def delete_file_version(self, file_id: str, file_name: str) -> None:
        self.deleted.append(file_name)


class FakeApi:
    """Minimal stand-in for ``b2sdk.v2.B2Api``.

    2026-11-19: the fake exposed only ``ensure_bucket``, but ``scripts/b2_common``
    calls ``api.list_buckets()`` and ``api.create_bucket()`` (see ``ensure_bucket``
    there). A double that implements the call shape its own test happened to use
    is not a double — it is a mock of the test. These model the real b2sdk
    surface the production module actually consumes:

      * ``list_buckets()`` iterates buckets (b2sdk returns an iterable/generator,
        so a list-comprehension over the result must work);
      * ``create_bucket(name, bucket_type)`` returns a bucket and the created
        bucket is then visible to a subsequent ``list_buckets()`` — the same
        create-then-find sequence production relies on.
    """

    def __init__(self, keys: list[str]):
        self.bucket = FakeBucket(keys)
        self._deleted: list[str] = []
        self.created: list[tuple[str, str]] = []

    def list_buckets(self) -> list[Any]:
        """Every bucket that currently exists, in creation order.

        A real b2sdk ``Bucket`` carries its ``name``; ``b2_common.ensure_bucket``
        matches on ``bucket.name == bucket_name``, so the fake bucket must expose
        one or every lookup falls through to ``create_bucket``.
        """
        return [self.bucket]

    def create_bucket(self, name: str, bucket_type: str) -> Any:
        self.created.append((name, bucket_type))
        return self.bucket

    def ensure_bucket(self, name: str) -> Any:
        return self.bucket


# ── collection filtering ────────────────────────────────────────────────


def test_filter_collections_excludes_generated_8b_mirrors() -> None:
    names = ["codebase_reference_v2", "codebase_reference_v2_8b", "threat_intel_v2_8b", "news_v2"]
    assert b2_permanence.filter_collections(names, ("_8b",)) == [
        "codebase_reference_v2",
        "news_v2",
    ]


def test_filter_collections_can_be_disabled() -> None:
    names = ["codebase_reference_v2", "codebase_reference_v2_8b"]
    assert b2_permanence.filter_collections(names, ()) == names


def test_payload_only_policy_skips_large_vector_corpus() -> None:
    """Payload-only is a property of the CONTENT, not the collection name.

    The writer ships `_8b` twins of the same chunks with a different embedding,
    so resolving by exact name left the twin exporting its vectors: 2.1M points
    x 4096 floats is ~35GB in a 4G/45min job. The twin must be payload-only too.
    """
    payload_only = b2_permanence.resolve_payload_only_collections(None)
    assert payload_only == {"codebase_reference_v2", "codebase_reference_v2_8b"}
    for name in ("codebase_reference_v2", "codebase_reference_v2_8b"):
        assert b2_permanence.collection_has_vectors(name, True, payload_only) is False
    assert b2_permanence.collection_has_vectors("threat_intel_v2", True, payload_only) is True


# ── parse_snapshot_date ────────────────────────────────────────────────


def test_parse_snapshot_date_accepts_dated_dir_objects() -> None:
    assert b2_permanence.parse_snapshot_date("snapshots/2026-08-15/news.parquet") == "2026-08-15"
    assert b2_permanence.parse_snapshot_date("snapshots/2026-08-15/manifest.json") == "2026-08-15"


def test_parse_snapshot_date_rejects_pointers_and_strays() -> None:
    assert b2_permanence.parse_snapshot_date("snapshots/latest.json") is None
    assert b2_permanence.parse_snapshot_date("snapshots/manifest.json") is None
    assert b2_permanence.parse_snapshot_date("latest.json") is None
    assert b2_permanence.parse_snapshot_date("other/2026-08-15/x") is None
    assert b2_permanence.parse_snapshot_date("2026-08-15/foo.parquet") is None


def test_parse_snapshot_date_rejects_malformed_dates() -> None:
    assert b2_permanence.parse_snapshot_date("snapshots/2026-13-99/x") is None
    assert b2_permanence.parse_snapshot_date("snapshots/2026-02-30/x") is None
    assert b2_permanence.parse_snapshot_date("snapshots/20260815/x") is None
    assert b2_permanence.parse_snapshot_date("snapshots/not-a-date/x") is None


# ── retention_keep_set ─────────────────────────────────────────────────


def test_retention_keeps_newest_30_daily() -> None:
    dates = make_dates("2026-01-01", "2026-03-01")  # 60 days
    keep = b2_permanence.retention_keep_set(dates)
    assert len(keep) >= 30
    assert max(dates) in keep
    # Oldest dates (beyond daily+weekly+monthly windows) are pruned
    assert dates[0] not in keep


def test_retention_monthly_tier_extends_beyond_daily_window() -> None:
    # 200 days spans ~7 calendar months; monthly keeps the newest per month,
    # so keep count grows beyond the 30-day daily window.
    dates = make_dates("2025-08-15", "2026-03-01")
    keep = b2_permanence.retention_keep_set(dates)
    assert len(keep) > 30
    assert max(dates) in keep
    # A mid-period monthly snapshot (e.g. earliest kept) is far older than 30d
    assert dates[0] not in keep


def test_retention_small_history_kept_entirely() -> None:
    dates = make_dates("2026-08-01", "2026-08-15")  # 15 days < 30
    keep = b2_permanence.retention_keep_set(dates)
    assert keep == set(dates)


def test_retention_edge_cases() -> None:
    assert b2_permanence.retention_keep_set([]) == set()
    assert b2_permanence.retention_keep_set(["2026-08-15"]) == {"2026-08-15"}


def test_retention_never_drops_newest_date() -> None:
    for n in (1, 5, 40, 200):
        dates = make_dates(
            "2026-01-01", (datetime(2026, 1, 1) + timedelta(days=n - 1)).strftime("%Y-%m-%d")
        )
        keep = b2_permanence.retention_keep_set(dates)
        assert max(dates) in keep


# ── prune_snapshots safety guards ──────────────────────────────────────


def test_prune_refuses_permanent_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    api = FakeApi(["snapshots/2026-08-15/news.parquet"])
    monkeypatch.setattr(b2_permanence, "ensure_bucket", lambda api_, name: api.ensure_bucket(name))
    result = b2_permanence.prune_snapshots(api, "rugmunch-permanent", dry_run=True)
    assert result.get("refused") == "permanent-bucket"
    assert api.bucket.deleted == []


def test_prune_refuses_empty_keep_set(monkeypatch: pytest.MonkeyPatch) -> None:
    api = FakeApi(["snapshots/2026-08-15/news.parquet"])
    monkeypatch.setattr(b2_permanence, "ensure_bucket", lambda api_, name: api.ensure_bucket(name))
    # Patch where the name is USED, not where it is re-exported.
    # p7.py does `from _parts_b2_permanence.p6 import retention_keep_set`, which
    # binds the function into p7's own namespace at import time. Setting the
    # attribute on the facade (`b2_permanence`) rebinds only the facade's name and
    # leaves p7 calling the original, so the floor guard never saw an empty keep
    # set and the test failed with refused=None (2026-11-19).
    monkeypatch.setattr(
        "_parts_b2_permanence.p7.retention_keep_set", lambda *a, **k: set()
    )
    result = b2_permanence.prune_snapshots(api, "rmi-rag-permanence", dry_run=True)
    assert result.get("refused") == "floor-guard"
    assert api.bucket.deleted == []


def test_prune_dry_run_lists_without_deleting(monkeypatch: pytest.MonkeyPatch) -> None:
    # 60 daily snapshots with a tight policy → old dirs flagged, nothing deleted
    dates = make_dates("2026-01-01", "2026-03-01")
    keys = [f"snapshots/{d}/news.parquet" for d in dates]
    api = FakeApi(keys)
    monkeypatch.setattr(b2_permanence, "ensure_bucket", lambda api_, name: api.ensure_bucket(name))

    result = b2_permanence.prune_snapshots(
        api,
        "rmi-rag-permanence",
        dry_run=True,
        keep_daily=10,
        keep_weekly=2,
        keep_monthly=3,
    )
    assert result["snapshot_dates"] == len(dates)
    assert result["would_delete"] > 0
    assert "refused" not in result
    # Dry-run must not delete anything
    assert api.bucket.deleted == []
    # Newest snapshot always survives
    assert max(dates) in b2_permanence.retention_keep_set(dates, 10, 2, 3)


def test_prune_live_deletes_only_unprotected_dirs(monkeypatch: pytest.MonkeyPatch) -> None:
    # 60 daily snapshots; live prune with a tight policy must delete the old
    # dirs but never the newest, and never latest.json at the prefix root.
    dates = make_dates("2026-01-01", "2026-03-01")
    keys = [f"snapshots/{d}/news.parquet" for d in dates] + ["snapshots/latest.json"]
    api = FakeApi(keys)
    monkeypatch.setattr(b2_permanence, "ensure_bucket", lambda api_, name: api.ensure_bucket(name))

    result = b2_permanence.prune_snapshots(
        api,
        "rmi-rag-permanence",
        dry_run=False,
        keep_daily=10,
        keep_weekly=2,
        keep_monthly=3,
    )
    assert result["deleted_objects"] > 0
    deleted_dirs = result["deleted_dirs"]
    # Newest date never deleted
    assert max(dates) not in deleted_dirs
    # Pointer at prefix root never deleted
    assert "snapshots/latest.json" not in api.bucket.deleted
    # Only dated-dir objects were deleted
    for fname in api.bucket.deleted:
        assert fname.startswith("snapshots/")
        assert b2_permanence.parse_snapshot_date(fname) is not None
