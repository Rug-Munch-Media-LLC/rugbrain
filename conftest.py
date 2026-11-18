"""Repo-wide pytest hooks: rule-derived markers, no hand-maintained lists.

  live         module reaches the network (real http/socket client usage)
  network      explicit alias for live — a module states its own intent
  integration  module reads env vars or credentials
  slow         node id recorded above 1s in the baseline run (tests/_slow_nodes.json)
  unit         everything else (default bucket)

An explicit module-level ``pytestmark`` is AUTHORITATIVE: the AST guess never
overrides a declaration (``pytestmark = pytest.mark.network`` / ``.unit``).
Without a declaration the guess only fires on real client usage — a bare URL
string (env default, docs link, endpoint handed to a fake client) is NOT a
live signal.  That rule silently deselected 85 hermetic modules until
2026-10-25 (e.g. tests/test_embed_chain.py: 7 tests collected, 0 ever run).
"""

from __future__ import annotations

import ast
import json
import pathlib

import pytest

_ROOT = pathlib.Path(__file__).parent
_SLOW_FILE = _ROOT / "tests" / "_slow_nodes.json"

_NET_MODULES = {
    "requests",
    "httpx",
    "aiohttp",
    "urllib",
    "urllib3",
    "socket",
    "websockets",
    "http",
    "pycurl",
    "grpc",
}

#: IMPORTING a net library is not the same as USING the network.
#:
#: ``httpx.ASGITransport`` drives a FastAPI app IN PROCESS — no socket, no DNS, no
#: service. Tagging those modules ``live`` meant the developer's own run excluded
#: them (repo addopts: ``-m 'not live and not slow'``) while the pre-push stage,
#: which passes its own ``-m 'not integration and not benchmark'`` and therefore
#: OVERRIDES addopts, ran them — so a red test was invisible until push (measured
#: 2026-11-13: six test_news_feed cases, all ASGI, blocked the push).
#:
#: A marker naming a transport that runs in memory is the signal that no network is
#: involved; trust it ahead of the import list.
_IN_PROCESS_TRANSPORTS = {"ASGITransport", "WSGITransport", "TestClient"}
_ENV_ATTRS = {"environ", "getenv", "putenv", "setenv"}
_KNOWN_MARKS = {"live", "network", "integration", "slow", "unit"}
_ALIASES = {"network": "live"}

_cache: dict[str, set[str]] = {}


def _signals(tree: ast.AST) -> set[str]:
    """Names/attributes that reveal network or env access."""
    seen: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            seen.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            seen.add((node.module or "").split(".")[0])
        elif isinstance(node, ast.Attribute):
            seen.add(node.attr)
        elif isinstance(node, ast.Name):
            seen.add(node.id)
    return seen


def _mark_names(node: ast.AST) -> set[str]:
    """Mark names in a ``pytestmark`` value (single mark or list of marks)."""
    names: set[str] = set()
    for sub in ast.walk(node):
        is_mark = (
            isinstance(sub, ast.Attribute)
            and isinstance(sub.value, ast.Attribute)
            and sub.value.attr == "mark"
        )
        if is_mark:
            names.add(sub.attr)
        elif isinstance(sub, ast.Constant) and sub.value in _KNOWN_MARKS:
            names.add(sub.value)
    return names


def _declared(tree: ast.AST) -> set[str] | None:
    """Marks the module declares itself, or None when it declares nothing."""
    for node in tree.body:  # type: ignore[attr-defined]
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if "pytestmark" in targets:
                return _mark_names(node.value)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id == "pytestmark" and node.value is not None:
                return _mark_names(node.value)
    return None


def classify(path: pathlib.Path) -> set[str]:
    """Return the marker set a test module earns: declaration first, guess second."""
    key = str(path)
    if key not in _cache:
        try:
            tree: ast.AST | None = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, ValueError):
            tree = None
        declared = _declared(tree) if tree is not None else None
        if declared:
            tags = {_ALIASES.get(mark, mark) for mark in declared}
        elif tree is not None:
            seen = _signals(tree)
            tags = set()
            # An in-process transport wins over the import list: see
            # _IN_PROCESS_TRANSPORTS for the defect this closes.
            if seen & _NET_MODULES and not seen & _IN_PROCESS_TRANSPORTS:
                tags.add("live")
            if seen & _ENV_ATTRS:
                tags.add("integration")
        else:
            tags = set()
        # A `live` module MUST also be `integration`, so the local selection
        # (addopts excludes `live`) and the pre-push selection (excludes
        # `integration`) agree. Tagged here, in the one place a module's tags are
        # decided, not only in the collection hook — otherwise classify() and the
        # markers an item actually receives disagree, which is its own drift.
        if "live" in tags:
            tags.add("integration")
        _cache[key] = tags
    return set(_cache[key])


def _slow_nodes() -> set[str]:
    try:
        return set(json.loads(_SLOW_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


@pytest.hookimpl(tryfirst=True)  # before the builtin -m deselection hook
def pytest_collection_modifyitems(config, items):
    slow = _slow_nodes()
    for item in items:
        path = pathlib.Path(str(item.path))
        tags = classify(path)
        if item.get_closest_marker("network"):
            tags.add("live")
        if item.nodeid.split("[")[0] in slow:
            tags.add("slow")
        # A `live` module MUST also be `integration`.
        #
        # The two selections are disjoint by default: the repo excludes `live`
        # (addopts) while the pre-push stage excludes `integration`, so a module
        # tagged only `live` is invisible in a developer's run and runs at push —
        # it can only ever fail at the worst moment. Making `live` imply
        # `integration` makes both selections agree, which is what
        # tests/test_selection_parity.py asserts (2026-11-13).
        if "live" in tags:
            tags.add("integration")
        if not tags & {"live", "integration"}:
            tags.add("unit")
        for tag in sorted(tags):
            item.add_marker(getattr(pytest.mark, tag))
