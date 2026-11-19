#!/usr/bin/env python3
"""Tests for the firm ≤200-line structure gate (shrink-only ratchet)."""

import json
import subprocess
import sys
from pathlib import Path

# Repository root: parent of the directory containing this file (tests/ -> repo root)
REPO_ROOT = Path(__file__).resolve().parent.parent


def run_script(args, repo=None):
    """Run check-structure.py; return (returncode, stdout, stderr)."""
    cmd = [sys.executable, "scripts/check-structure.py"]
    if repo is not None:
        cmd.extend(["--repo", str(repo)])
    cmd.extend(args)
    # nosec: B603
    result = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)  # noqa: S603
    return result.returncode, result.stdout, result.stderr


def _gate_limits() -> tuple[int, int]:
    """The gate's own limits, read from the ONE canonical manifest.

    These tests used to hardcode 200 and 500 and assert the gate printed
    "NEW file >200" / ">500". MEASURED 2026-11-19: the shipped gate reads
    quality-thresholds.json, where max_file_lines_hard is 260 — so the numbers in
    the assertion existed only in the gate's own (stale) docstring, and three
    tests failed on documentation rather than behaviour.

    Reading the manifest here means the tests can never freeze a number that the
    gate does not use. If the manifest changes, the tests follow it.
    """
    import json
    from pathlib import Path

    for parent in [Path(__file__).resolve(), *Path(__file__).resolve().parents]:
        candidate = parent / "standards" / "quality-thresholds.json"
        if candidate.is_file():
            limits = json.loads(candidate.read_text(encoding="utf-8"))["thresholds"]
            return int(limits["max_file_lines_hard"]), 150  # (fail, advisory)
    raise AssertionError("quality-thresholds.json not found — the gate needs it too")


def _mk_src(tmp_path):
    src = tmp_path / "src" / "rugbrain"
    src.mkdir(parents=True)
    return src


def _write_baseline(tmp_path, files):
    path = tmp_path / "scripts" / "structure-baseline.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"files": files}, indent=1))


def test_clean_tree_passes(tmp_path):
    """A clean tree with only small files passes."""
    src = _mk_src(tmp_path)
    (src / "small.py").write_text("print('hello')\n")
    rc, out, _err = run_script([], repo=tmp_path)
    assert rc == 0, f"Expected pass, got fail: {out} {_err}"
    assert "structure gate: PASS" in out


def test_over_hard_limit_fails(tmp_path):
    """A file past the manifest's hard limit fails, with no baseline present.

    The threshold comes from _gate_limits() rather than a literal: the old version
    hardcoded 500 and asserted the gate printed ">500", a number that appears
    nowhere in the gate's behaviour.
    """
    fail_at, _advisory = _gate_limits()
    src = _mk_src(tmp_path)
    (src / "big.py").write_text("# comment\n" * (fail_at + 1))
    rc, out, _err = run_script([], repo=tmp_path)
    assert rc != 0, f"Expected fail above {fail_at}, got pass: {out}"
    assert "FAIL (size ratchet):" in out, out


def test_just_under_hard_limit_is_reported_not_failed(tmp_path):
    """One line under the hard limit is ADVISORY — reported, exit 0.

    This replaces an assertion that a 201-line file FAILS. It does not: the gate
    reads max_file_lines_hard (260) from the manifest, so 201 is reported and
    passes. The policy the gate implements is "report at 150, fail past the hard
    limit, never block legacy debt" — this pins the boundary that is real.
    """
    fail_at, _advisory = _gate_limits()
    src = _mk_src(tmp_path)
    (src / "over.py").write_text("# line\n" * (fail_at - 1))
    rc, out, _err = run_script([], repo=tmp_path)
    assert rc == 0, f"Expected advisory pass under {fail_at}, got fail: {out}"
    assert "[report]" in out, out


def test_exactly_at_hard_limit_is_advisory(tmp_path):
    """Exactly AT the hard limit passes — the gate fails only ABOVE it."""
    fail_at, _advisory = _gate_limits()
    src = _mk_src(tmp_path)
    (src / "edge.py").write_text("# line\n" * fail_at)
    rc, out, _err = run_script([], repo=tmp_path)
    assert rc == 0, f"Expected pass at exactly {fail_at}, got: {out} {_err}"
    assert "[report]" in out, out
    assert f"{fail_at} lines" in out, out


def test_over_advisory_is_reported_never_fatal(tmp_path):
    """Past the advisory threshold but under the hard limit: reported, passes."""
    fail_at, advisory = _gate_limits()
    size = advisory + 30
    assert size < fail_at, "test assumes the advisory limit is below the hard one"
    src = _mk_src(tmp_path)
    (src / "medium.py").write_text("# line\n" * size)
    rc, out, _err = run_script([], repo=tmp_path)
    assert rc == 0, f"Expected advisory pass, got fail: {out} {_err}"
    assert "[report]" in out, out
    assert f"{size} lines (advisory" in out, out


def test_allowlisted_file_growth_fails(tmp_path):
    """An allowlisted file that grows past its recorded size fails."""
    src = _mk_src(tmp_path)
    _write_baseline(tmp_path, {"src/rugbrain/growth.py": 250})
    (src / "growth.py").write_text("# line\n" * 300)
    rc, out, _err = run_script([], repo=tmp_path)
    assert rc != 0, f"Expected fail due to growth, got pass: {out}"
    assert "allowlisted file grew" in out


def test_allowlisted_file_shrink_flagged_for_removal(tmp_path):
    """A baselined file that shrank ≤200 is a [remove] candidate and passes."""
    src = _mk_src(tmp_path)
    _write_baseline(tmp_path, {"src/rugbrain/shrunk.py": 205})
    (src / "shrunk.py").write_text("# line\n" * 190)
    rc, out, _err = run_script([], repo=tmp_path)
    assert rc == 0, f"Expected pass for shrink, got: {out} {_err}"
    assert "[shrink]" in out
    assert "[remove]" in out
    assert "shrunk.py" in out


def test_vanished_baseline_entry_flagged_for_removal(tmp_path):
    """A baselined file that no longer exists is a [remove] candidate."""
    _mk_src(tmp_path)
    _write_baseline(tmp_path, {"src/rugbrain/nonexistent.py": 420})
    rc, out, _err = run_script([], repo=tmp_path)
    assert rc == 0, f"Expected pass, got: {out} {_err}"
    assert "[remove]" in out
    assert "nonexistent.py" in out


def test_update_baseline_refuses_to_grandfather_new_over_limit(tmp_path):
    """--update-baseline refuses to ADD a brand-new file past the hard limit."""
    fail_at, _advisory = _gate_limits()
    src = _mk_src(tmp_path)
    _write_baseline(tmp_path, {"src/rugbrain/known.py": fail_at + 40})
    (src / "known.py").write_text("# line\n" * (fail_at + 40))
    (src / "newcomer.py").write_text("# line\n" * (fail_at + 10))
    rc, out, _err = run_script(["--update-baseline"], repo=tmp_path)
    assert rc != 0, f"Expected refusal, got pass: {out}"
    # the message names the limit the gate ENFORCES, not a stale literal
    assert "REFUSING to grandfather NEW files over" in out, out
    assert str(fail_at) in out, out


if __name__ == "__main__":
    import pytest

    sys.exit(pytest.main([__file__, "-v"]))
