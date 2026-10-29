"""The deliverable: an as-of answer does not move when the present changes.

Builds two parquet snapshots of the same series. Between them a *restatement*
rewrites the 2026-10-20 close and a new 2026-10-28 observation appears. The as-of
query bounded by ``known_at`` returns the identical value and identical
``event_at`` from both files; the unbounded query is the one that moves, which is
exactly why the knowledge clock is required.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from rugbrain.pit import AsOfSpec
from rugbrain.pit.duck import AmbiguousSnapshot, query_as_of

SCHEMA = pa.schema(
    [
        ("token", pa.string()),
        ("ts", pa.timestamp("us")),
        ("close", pa.float64()),
        ("_seq", pa.int64()),
        ("_ingested_at", pa.timestamp("us")),
    ]
)

EARLY_KNOWLEDGE = [
    ("ethereum", datetime(2026, 10, 20), 1000.0, 1, datetime(2026, 10, 20, 1)),
    ("ethereum", datetime(2026, 10, 25), 2000.0, 2, datetime(2026, 10, 25, 1)),
]

PRESENT_DAY = [
    *EARLY_KNOWLEDGE,
    ("ethereum", datetime(2026, 10, 28), 3000.0, 3, datetime(2026, 10, 28, 1)),
    # Restatement: the 10-20 close is rewritten, learned on 10-28.
    ("ethereum", datetime(2026, 10, 20), 1111.0, 4, datetime(2026, 10, 28, 2)),
]

PROBE = [("ethereum", datetime(2026, 10, 22))]


def _snapshot(tmp_path: Path, name: str, rows: list[tuple[object, ...]]) -> str:
    """Write one parquet snapshot and return its path."""
    arrays = [pa.array([row[i] for row in rows], SCHEMA.field(i).type) for i in range(len(SCHEMA))]
    path = tmp_path / f"{name}.parquet"
    pq.write_table(pa.Table.from_arrays(arrays, schema=SCHEMA), path)
    return str(path)


def test_asof_answer_is_identical_before_and_after_a_restatement(
    tmp_path: Path,
) -> None:
    then = _snapshot(tmp_path, "then", EARLY_KNOWLEDGE)
    now = _snapshot(tmp_path, "now", PRESENT_DAY)
    known = datetime(2026, 10, 23)

    (before,) = query_as_of(then, PROBE, spec=AsOfSpec(known_at=known))
    (after,) = query_as_of(now, PROBE, spec=AsOfSpec(known_at=known))

    assert before.status == "ok"
    assert before.event_at == "2026-10-20 00:00:00"
    assert before.values["close"] == 1000.0
    assert (after.values["close"], after.event_at) == (
        before.values["close"],
        before.event_at,
    )


def test_present_day_knowledge_does_show_the_restatement(tmp_path: Path) -> None:
    now = _snapshot(tmp_path, "now", PRESENT_DAY)

    (point,) = query_as_of(now, PROBE)

    assert point.values["close"] == 1111.0
    assert point.tie == "_seq"


def test_probe_before_the_first_row_is_unknown_not_the_next_row(tmp_path: Path) -> None:
    then = _snapshot(tmp_path, "then", EARLY_KNOWLEDGE)

    (point,) = query_as_of(then, [("ethereum", datetime(2026, 10, 1))])

    assert point.status == "unknown"
    assert point.event_at is None
    assert point.values["close"] is None


def test_tie_break_prefers_seq_then_ingest_then_refuses(tmp_path: Path) -> None:
    rows = [
        ("ethereum", datetime(2026, 10, 20), 1.0, 5, datetime(2026, 10, 20, 2)),
        ("ethereum", datetime(2026, 10, 20), 2.0, 7, datetime(2026, 10, 20, 1)),
    ]
    (by_seq,) = query_as_of(_snapshot(tmp_path, "seq", rows), PROBE)
    assert (by_seq.values["close"], by_seq.tie) == (2.0, "_seq")

    ingested = [
        ("ethereum", datetime(2026, 10, 20), 1.0, None, datetime(2026, 10, 20, 2)),
        ("ethereum", datetime(2026, 10, 20), 2.0, None, datetime(2026, 10, 20, 3)),
    ]
    (by_ingest,) = query_as_of(_snapshot(tmp_path, "ingest", ingested), PROBE)
    assert (by_ingest.values["close"], by_ingest.tie) == (2.0, "_ingested_at")

    undefined = [
        ("ethereum", datetime(2026, 10, 20), 1.0, None, None),
        ("ethereum", datetime(2026, 10, 20), 2.0, None, None),
    ]
    with pytest.raises(AmbiguousSnapshot):
        query_as_of(_snapshot(tmp_path, "undefined", undefined), PROBE)


def test_empty_probe_list_is_rejected() -> None:
    with pytest.raises(ValueError):
        query_as_of("s3://bucket/x/*.parquet", [])
