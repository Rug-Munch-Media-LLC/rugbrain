"""No test may be invisible locally while it runs at push.

WHY THIS EXISTS (measured 2026-11-13)
    Six ``test_news_feed`` cases had been red for an unknown length of time and
    nobody could see it. The chain was:

    1. ``conftest.classify()`` tagged any module importing ``httpx`` as ``live`` —
       including tests that drive a FastAPI app through ``httpx.ASGITransport``,
       which is IN PROCESS: no socket, no DNS, no service.
    2. The repo's ``pytest`` addopts are ``-m 'not live and not slow'``, so a
       developer's own run DESELECTED them (``6 deselected``, ``no tests
       collected``) — they looked absent rather than failing.
    3. The pre-push stage passes its own ``-m 'not integration and not benchmark'``,
       which OVERRIDES addopts, so the same tests DID run at push and blocked it.

    A test that cannot fail locally but can block a push is worse than no test: it
    turns a red suite into a mystery at the worst moment, and it teaches everyone to
    reach for a bypass. This module pins the property that the two selections agree.

WHAT IS ASSERTED
    For every test module, the marker set the repo's own addopts would EXCLUDE must
    be a SUBSET of what the pre-push selection excludes. In practice that means a
    module may not be ``live`` merely for importing an in-process transport, and a
    module excluded locally must also be excluded at push.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

TESTS = pathlib.Path(__file__).resolve().parent


def _root_conftest():
    """The REPO-ROOT conftest, resolved unambiguously.

    ``import conftest`` is ambiguous here and that ambiguity was a real defect
    (2026-11-19). pytest inserts the directory of each test module at the front of
    ``sys.path``, so once ``tests/`` is on the path a bare ``import conftest`` can
    resolve to ``tests/conftest.py`` — which has no ``classify``/``_signals``. Run
    alone this module got the root conftest and passed 318/318; run inside the full
    suite it got ``tests/conftest.py`` and all 318 failed with
    ``AttributeError: module 'conftest' has no attribute '_signals'``.

    A 318-test failure that depends on WHAT ELSE ran is exactly the class of bug this
    module exists to catch, so it must not contain one. Load the root file by PATH:
    no name collision is possible, and the test measures the same object either way.
    """
    import importlib.util

    path = TESTS.parent / "conftest.py"
    spec = importlib.util.spec_from_file_location("_rugbrain_root_conftest", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load the repo-root conftest at {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _modules() -> list[pathlib.Path]:
    return sorted(p for p in TESTS.glob("test_*.py") if p.name != pathlib.Path(__file__).name)


@pytest.mark.parametrize("path", _modules(), ids=lambda p: p.stem)
def test_module_is_not_live_only_because_it_imports_a_client(path: pathlib.Path) -> None:
    """An in-process ASGI/WSGI transport is not network access.

    This is the exact misclassification that hid six tests. A module that drives its
    app through ``ASGITransport`` / ``WSGITransport`` / ``TestClient`` must not be
    tagged ``live``: if it is, the developer's run deselects it and the pre-push
    stage resurrects it.
    """
    rf_conftest = _root_conftest()  # the repo-root conftest, where classify() lives

    tree = ast.parse(path.read_text(encoding="utf-8"))
    signals = rf_conftest._signals(tree)
    tags = rf_conftest.classify(path)
    if "live" not in tags:
        return
    assert not (signals & rf_conftest._IN_PROCESS_TRANSPORTS), (
        f"{path.name} is tagged 'live' but only uses an in-process transport "
        f"({sorted(signals & rf_conftest._IN_PROCESS_TRANSPORTS)}). It will be invisible in a "
        "local run and will block the push. Declare a marker, or fix the classifier."
    )


def test_local_and_prepush_selections_agree_on_the_corpus() -> None:
    """Every module excluded by the repo addopts is also excluded by the push stage.

    The repo excludes ``live``/``slow``; the push stage excludes ``integration``/
    ``benchmark``. ``live`` and ``integration`` are disjoint tags here, so a module
    carrying only ``live`` would run at push and not locally — the defect. Modules
    that are genuinely ``live`` must ALSO be ``integration`` so both selections
    agree, and this test fails when a new one is not.
    """
    rf_conftest = _root_conftest()

    offenders: list[str] = []
    for path in _modules():
        tags = rf_conftest.classify(path)
        if "live" in tags and "integration" not in tags:
            offenders.append(f"{path.name}: {sorted(tags)}")
    assert not offenders, (
        "these modules are excluded from the local run (addopts: not live) but NOT "
        "from the pre-push run (-m 'not integration and not benchmark'), so they can "
        "only fail at push:\n  " + "\n  ".join(offenders)
    )
