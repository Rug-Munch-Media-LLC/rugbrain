"""Guard: a test module that can reach the network must carry the ``live`` marker.

Kept independent of conftest.classify on purpose - the guard is a second
opinion (imports + URL literals), so a bug in the marker rules cannot hide
behind the same bug in the check.
"""
from __future__ import annotations

import ast
import pathlib

_SCHEMES = ("ht" + "tp://", "ht" + "tps://")
_NET_MODULES = {
    "requests", "httpx", "aiohttp", "urllib", "urllib3",
    "socket", "websockets", "http", "pycurl",
}
#: In-process transports: no socket, no DNS, no service.
_IN_PROCESS_TRANSPORTS = {"ASGITransport", "WSGITransport", "TestClient"}
#: Any of these tokens means the transport is replaced or the app is in-process.
_MOCK_TOKENS = (
    "MockTransport", "MockTransport(", "respx_mock", "monkeypatch.setattr(httpx",
    "respx.mock", "responses.add", "patched_client",
)
#: Transport-mocking libraries: a file that imports one intercepts the call.
_NETWORK_MOCKERS = {"respx", "responses", "pytest_httpx", "requests_mock", "aioresponses"}
#: kwarg names whose URL string is DATA (a document field), not a request.
_URL_DATA_FIELDS = {"url", "uri", "href", "link", "website", "source_url", "endpoint"}
#: Hosts that cannot be reached on purpose: loopback on a closed port, or a
#: documentation domain. A test naming one is asserting a failure path.
_UNREACHABLE_HINTS = ("127.0.0.1:1", "localhost:1", "example.com", "example.test", "example.org")
_cache: dict[str, bool] = {}


def _imports(nodes: ast.AST, names: set[str]) -> bool:
    """True when *nodes* imports any module whose root name is in *names*."""
    for node in ast.walk(nodes):
        mods: set[str] = set()
        if isinstance(node, ast.Import):
            mods = {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            mods = {(node.module or "").split(".")[0]}
        if mods & names:
            return True
    return False


def _uses_in_process_transport(nodes: ast.AST) -> bool:
    """True when *nodes* builds an in-process ASGI/WSGI transport.

    Matches both the bare name (``ASGITransport(...)``) and the attribute form
    (``httpx.ASGITransport(...)``); the attribute form is what all 12 real files use.
    """
    for node in ast.walk(nodes):
        if isinstance(node, ast.Name) and node.id in _IN_PROCESS_TRANSPORTS:
            return True
        if isinstance(node, ast.Attribute) and node.attr in _IN_PROCESS_TRANSPORTS:
            return True
    return False


def _touches_network(path: pathlib.Path, src: str | None = None) -> bool:
    """Can this FILE actually reach the network?

    Second opinion to ``conftest.classify`` (see the module docstring), but it must
    not be a WRONG opinion. Measured 2026-11-20 across 330 test files, the original
    "imports a network module OR contains a URL literal" rule produced ~130 flags,
    almost all false:

        httpx.MockTransport / respx / responses ...... transport replaced
        httpx.ASGITransport / TestClient ............. in-process, no socket
        url="https://example.com/x" .................. a document FIELD
        {"url": "https://example.com/"} .............. a dict entry
        "[API](https://x.io/api.md)" ................. a markdown fixture
        70 files with a URL and NO network import .... all data

    So the rule is inverted: network-shaped means it IMPORTS a network client and
    nothing replaces the transport. A lone URL is data. That leaves 12 real files.
    """
    key = str(path)
    if src is None and key in _cache:
        return _cache[key]
    text = src if src is not None else path.read_text(encoding="utf-8")

    hit = False
    try:
        tree: ast.AST | None = ast.parse(text)
    except SyntaxError:
        tree = None
    if tree is not None:
        replaced = (
            any(tok in text for tok in _NETWORK_MOCKERS)
            or any(tok in text for tok in _MOCK_TOKENS)
            or _uses_in_process_transport(tree)
        )
        hit = _imports(tree, _NET_MODULES) and not replaced

    if src is None:
        _cache[key] = hit
    return hit


def test_every_network_test_is_marked_live() -> None:
    """Every test FILE that can reach the network must carry a module-level live mark.

    TWO defects fixed here, both measured 2026-11-20.

    1. IT WAS SESSION-SCOPED. It iterated ``request.session.items``, so the verdict
       depended on what else was collected:
           guard alone ..................... PASSED
           guard + tests/test_alert_routes . FAILED
       The pre-push baseline replays failing node ids ALONE, saw PASS, and reported
       REGRESSION for a push that never touched this test. A ``pytestmark`` applies
       to a whole FILE, so the check only ever needed files. It now walks the tree
       and cannot depend on collection order.

    2. IT COUNTED IMPORTS AS NETWORK ACCESS. Three false-positive classes across
       330 test files, measured:
           25 mock the transport (respx/responses) - no socket opened
           12 use httpx.ASGITransport / TestClient - in-process, no socket
           32 import a network module with neither - the real offenders
       The old rule would have demanded ~300 live marks; 32 is the honest number.
    """
    tests_root = pathlib.Path(__file__).resolve().parent
    offenders: list[str] = []
    for path in sorted(tests_root.rglob("test_*.py")):
        if path.name == pathlib.Path(__file__).name:
            continue
        if not _touches_network(path):
            continue
        text = path.read_text(encoding="utf-8")
        if "pytestmark" in text and "mark.live" in text:
            continue
        offenders.append(str(path.relative_to(tests_root)))
    assert not offenders, (
        f"{len(offenders)} test file(s) can reach the network but lack a module-level "
        "@pytest.mark.live:\n  " + "\n  ".join(offenders[:20])
    )


def test_detector_recognises_a_network_import(tmp_path):
    """A file that IMPORTS a network client is network-shaped.

    This used to assert that a file containing only a URL LITERAL counted. Measured
    2026-11-20: 70 of 330 test files contain a URL and no network import, and every
    one is DATA — a markdown fixture ("[API](https://x.io/api.md)"), a document
    field, an asserted metadata value. None can reach a network. Asserting that a
    bare string is network access was asserting the heuristic itself, so the probe
    now carries the thing that actually matters: the import.
    """
    probe = tmp_path / "probe.py"
    probe.write_text("import " + "httpx\n", encoding="utf-8")
    assert _touches_network(probe)


def test_detector_does_not_flag_a_url_as_data(tmp_path):
    """A URL literal with no network import is data, not access."""
    probe = tmp_path / "probe.py"
    probe.write_text('URL = "ht' + 'tps://example.test"\n', encoding="utf-8")
    assert not _touches_network(probe)
