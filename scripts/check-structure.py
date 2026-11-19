#!/usr/bin/env python3
"""check-structure.py — firm per-file size policy (shrink-only ratchet).

Policy: >150 REPORTED · above the manifest's max_file_lines_hard HARD FAILs
unless allowlisted (currently 260 — read at runtime, never spelled here) ·
allowlisted files may never GROW. ``--update-baseline`` only ever
removes/shrinks; per-repo roots via [tool.fleet-gates].scan-roots.

2026-11-19: this docstring said ">200 HARD FAIL ... >500 HARD FAIL" while the
code read max_file_lines_hard=260 from quality-thresholds.json. The numbers were
real once and outlived their reason — the exact drift ``_canon_thresholds()``
exists to prevent, left in the one place nothing machine-checks: the comment.

Usage:
  python3 scripts/check-structure.py --repo .                 # gate
  python3 scripts/check-structure.py --repo . --update-baseline
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _canon_thresholds() -> tuple[int, int]:
    """(max_file_lines_hard, max_func_lines_hard) from the ONE canonical manifest.

    NO GATE HARDCODES A NUMBER (2026-11-12). The fleet measured 45 of 45 repos
    drifting, four distinct hashes of the same gate file in circulation, because a
    number copied from a doc outlives the doc. A missing manifest is fatal rather
    than defaulted: falling back to a number recreates the drift.
    """
    import json as _json
    from pathlib import Path

    for parent in [Path(__file__).resolve(), *Path(__file__).resolve().parents]:
        candidate = parent / "standards" / "quality-thresholds.json"
        if candidate.is_file():
            limits = _json.loads(candidate.read_text(encoding="utf-8"))["thresholds"]
            return int(limits["max_file_lines_hard"]), int(limits["max_func_lines_hard"])
    raise SystemExit(
        "FATAL: cannot find standards/quality-thresholds.json; refusing to guess a limit"
    )


ADVISORY_THRESHOLD = 150
FAIL_THRESHOLD = _canon_thresholds()[0]
GOD_THRESHOLD = _canon_thresholds()[1]
DEFAULT_BASELINE = "scripts/structure-baseline.json"

_SKIP = ".git .hg .svn node_modules __pycache__ .venv venv dist build .mypy_cache .ruff_cache .pytest_cache site-packages mutants .tox .nox htmlcov .next coverage .openhands"
SKIP_DIRS = frozenset(_SKIP.split())
SKIP_TOP = frozenset(["scripts", "tests", "docs", "migrations", ".github", ".forgejo"])


def count_lines(path: Path) -> int:
    """Return the line count of one file (0 when unreadable)."""
    try:
        return len(path.read_text(errors="ignore").splitlines())
    except OSError:
        return 0


def scan(root: Path, scan_roots: tuple[str, ...]) -> dict[str, int]:
    """Map posix path -> line count for every scanned *.py > ADVISORY."""
    sizes: dict[str, int] = {}
    for rel in scan_roots:
        base = root / rel
        if not base.is_dir():
            continue
        for p in base.rglob("*.py"):
            if any(part in SKIP_DIRS for part in p.parts):
                continue
            # Gate toolkit (check-*.py / ci-gate-*) is tooling, not product code.
            if p.name.startswith(("check-", "ci-gate")):
                continue
            n = count_lines(p)
            if n > ADVISORY_THRESHOLD:
                sizes[p.relative_to(root).as_posix()] = n
    return sizes


def resolve_scan_roots(root: Path, explicit: tuple[str, ...]) -> tuple[str, ...]:
    """Explicit > [tool.fleet-gates].scan-roots > auto-detect (no repo defaults)."""
    if explicit:
        return explicit
    cfg = root / "pyproject.toml"
    if cfg.exists():
        try:
            import tomllib

            tool = tomllib.loads(cfg.read_text(encoding="utf-8")).get("tool", {})
        except (ImportError, OSError, ValueError):
            tool = {}
        roots = (tool.get("fleet-gates") or {}).get("scan-roots")
        if roots:
            return tuple(str(r) for r in roots)
    src = root / "src"
    if src.is_dir():
        subs = sorted(
            d.name
            for d in src.iterdir()
            if d.is_dir() and not d.name.startswith(".") and not d.name.endswith(".egg-info")
        )
        return tuple(f"src/{s}" for s in subs) or ("src",)
    top = tuple(
        sorted(
            d.name
            for d in root.iterdir()
            if d.is_dir()
            and not d.name.startswith(".")
            and d.name not in SKIP_TOP
            and d.name not in SKIP_DIRS
            and any(d.rglob("*.py"))
        )
    )
    if top:
        return top
    return ("scripts",) if (root / "scripts").is_dir() else (".",)


def load_baseline(path: Path) -> dict[str, int]:
    """Read the shrink-only file-size allowlist from JSON."""
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text()).get("files", {})
    except (OSError, json.JSONDecodeError):
        return {}


def write_baseline(path: Path, sizes: dict[str, int]) -> None:
    """Write the file-size allowlist to JSON."""
    payload = {
        "thresholds": {
            "advisory": ADVISORY_THRESHOLD,
            "fail": FAIL_THRESHOLD,
            "hard": GOD_THRESHOLD,
        },
        "files": dict(sorted(sizes.items())),
    }
    path.write_text(json.dumps(payload, indent=1) + "\n")


def _is_test_file(rel: str) -> bool:
    """In a test module a 'function' is a test case, not a responsibility."""
    name = rel.rsplit("/", 1)[-1]
    return name.startswith("test_") or "/tests/" in rel or rel.startswith("tests/")


def _structure(rel: str) -> dict:
    """Structural facts for one repo-relative path, or {} when unreadable."""
    import structure_metrics as sm

    candidate = Path(__file__).resolve().parent.parent / rel
    return (sm.inspect_file(candidate) or {}) if candidate.is_file() else {}


def _why_structural(facts: dict) -> str:
    """The structural reason a file failed, in the rule's own terms.

    Never a line count: '194 lines' teaches a reader to shave lines, which is the
    behaviour MODULE-BOUNDARIES R4 forbids.
    """
    import structure_metrics as sm

    if not facts:
        return "unreadable; could not measure structure"
    reasons: list[str] = []
    funcs = facts.get("functions", 0)
    if funcs > sm.MAX_FUNCTIONS_IN_FILE:
        reasons.append(f"{funcs} functions (one module should expose one job's worth)")
    worst = facts.get("worst_cognitive", 0)
    if worst > sm.COGNITIVE_CEILING:
        reasons.append(f"hardest function cognitive {worst} (ceiling {sm.COGNITIVE_CEILING})")
    return "; ".join(reasons) or "holds more than one responsibility - split by job"


def _is_structurally_one_unit(rel: str, facts: dict) -> bool:
    """True when a long file still holds ONE coherent job."""
    import structure_metrics as sm

    if not facts:
        return False
    if facts.get("worst_cognitive", 0) > sm.COGNITIVE_CEILING:
        return False
    if _is_test_file(rel):
        return True
    return facts.get("functions", 0) <= sm.MAX_FUNCTIONS_IN_FILE


def _classify_allowlisted(
    path: str, n: int, recorded: int
) -> tuple[list[str], list[str], list[str]]:
    """(failures, shrinks, removals) for a file already in the allowlist."""
    failures: list[str] = []
    shrinks: list[str] = []
    removals: list[str] = []
    if n > recorded:
        failures.append(f"{path}: {recorded} -> {n} lines (allowlisted file grew)")
    elif n < recorded:
        shrinks.append(f"{path}: {recorded} -> {n} (run --update-baseline)")
    if n <= FAIL_THRESHOLD:
        removals.append(f"{path}: {n} lines (<= {FAIL_THRESHOLD} — remove from allowlist)")
    return failures, shrinks, removals


def _classify_new(path: str, n: int) -> tuple[list[str], list[str]]:
    """(failures, reports) for a file the allowlist has never seen.

    LENGTH ONLY SELECTS; STRUCTURE DECIDES (2026-11-12). A 194-line file holding one
    job is not a defect, and a failure must say which job it found too many of - not
    how many lines it counted.
    """
    if n <= FAIL_THRESHOLD:
        return [], [f"{path}: {n} lines (advisory > {ADVISORY_THRESHOLD})"]
    facts = _structure(path)
    if _is_structurally_one_unit(path, facts):
        return [], []
    return [f"{path}: {_why_structural(facts)}"], []


def evaluate(
    sizes: dict[str, int], base: dict[str, int]
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Classify every scanned file: (failures, reports, shrinks, removals).

    Split into two named classifiers for the complexity gate: an allowlisted file has
    a recorded number to move against and a new one has to be judged structurally,
    which are different questions sharing a loop.
    """
    failures: list[str] = []
    reports: list[str] = []
    shrinks: list[str] = []
    removals: list[str] = []
    for path, n in sorted(sizes.items()):
        if path in base:
            f, sh, rm = _classify_allowlisted(path, n, base[path])
        else:
            f, rep = _classify_new(path, n)
            sh, rm = [], []
            reports.extend(rep)
        failures.extend(f)
        shrinks.extend(sh)
        removals.extend(rm)
    for path, recorded in sorted(base.items()):
        if path not in sizes:
            removals.append(
                f"{path}: recorded {recorded} — gone or <= {ADVISORY_THRESHOLD} (remove)"
            )
    return failures, reports, shrinks, removals


def update_baseline(sizes: dict[str, int], old: dict[str, int], path: Path) -> int:
    """Regenerate the allowlist; only removals/shrinks are permitted."""
    bootstrap = not path.exists()
    raised = {k: (old[k], v) for k, v in sizes.items() if k in old and v > old[k]}
    new_over = [k for k, v in sizes.items() if k not in old and v > FAIL_THRESHOLD]
    if raised:
        print("REFUSING to raise the structure baseline (shrink-only):")
        for k, (o, n) in sorted(raised.items()):
            print(f"  {k}: {o} -> {n}")
        return 1
    if new_over and not bootstrap:
        # was a hardcoded ">200" while FAIL_THRESHOLD reads 260 from the
        # manifest — the message contradicted the enforcement. Name the
        # limit the gate actually applies (2026-11-19).
        print(f"REFUSING to grandfather NEW files over {FAIL_THRESHOLD} lines (split them first):")
        for k in sorted(new_over):
            print(f"  {k}: {sizes[k]}")
        return 1
    kept = {k: min(old[k], sizes[k]) for k in old if k in sizes and sizes[k] > FAIL_THRESHOLD}
    if bootstrap:
        kept.update({k: v for k, v in sizes.items() if v > FAIL_THRESHOLD})
    write_baseline(path, kept)
    print(f"structure baseline updated: {path} ({len(kept)} files > {FAIL_THRESHOLD})")
    return 0


def main() -> int:
    """CLI entry: enforce the firm <=200 policy and the shrink-only allowlist."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--baseline", default=DEFAULT_BASELINE)
    ap.add_argument("--scan-root", action="append", dest="scan_roots")
    ap.add_argument("--update-baseline", action="store_true")
    args = ap.parse_args()

    root = Path(args.repo).resolve()
    scan_roots = resolve_scan_roots(root, tuple(args.scan_roots or ()))
    print(f"structure gate: scan roots = {', '.join(scan_roots)}")
    sizes = scan(root, scan_roots)
    baseline_path = root / args.baseline
    old = load_baseline(baseline_path)
    if args.update_baseline:
        return update_baseline(sizes, old, baseline_path)
    failures, reports, shrinks, removals = evaluate(sizes, old)
    print(
        f"structure gate: {len(sizes)} files > {ADVISORY_THRESHOLD} lines (allowlisted: {len(old)})"
    )
    for line in reports:
        print(f"  [report] {line}")
    for line in shrinks:
        print(f"  [shrink] {line}")
    for line in removals:
        print(f"  [remove] {line}")
    if failures:
        print("\nFAIL (size ratchet):")
        for line in failures:
            print(f"  - {line}")
        return 1
    print("structure gate: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
