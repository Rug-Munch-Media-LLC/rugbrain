#!/usr/bin/env python3
"""fetch_gmgn_sweep.py — capture one gmgn market sweep as an ingestible snapshot.

ONE JOB: call the gmgn MCP sweep tools once, flatten each result to one JSON line, and
write a snapshot the existing `ingest_gmgn_docs.py` path can embed unchanged.

WHY THIS EXISTS, AND WHY IT IS NOT IN THE SCANNER. MEASURED 2026-11-29: the scanner
already consumes dexscreener, helius, rugcheck, birdeye and coingecko as LIVE data, but
gmgn appears only as a referral LINK (`referrals_gmgn.py`). So "what is launching right
now, and who is buying it" is a question the fleet cannot answer at all.

That question is CORPUS-shaped, not request-shaped: it is about the population of tokens
over time, not about the one token a user just scanned. Putting a per-token gmgn call in
the scan path would add latency to a user-facing request for data nobody asked for. A
sweep into rugbrain answers it for every token at once, forever, and stays queryable.

The gmgn MCP already exposes exactly the surface a sweep needs — `gmgn_trending`,
`gmgn_new_tokens`, `gmgn_about_to_bond`, `gmgn_bonded`, `gmgn_hot_searches`,
`gmgn_smart_money`, `gmgn_kol_trades` — so this calls those rather than re-implementing
an API client, and writes the SAME JSONL shape `ingest_gmgn_docs.py` already consumes.

## Shape

One JSON object per line, matching what `ingest_gmgn_docs._chunks()` expects:
    {"url": <stable id>, "title": <one-line summary>, "text": <the row, rendered>}

The `url` is a deterministic id so a re-sweep UPDATES a token's row rather than adding a
duplicate — the corpus must not grow by one copy per sweep.

Exit: 0 wrote a snapshot · 2 the MCP was unreachable (a sweep that silently wrote an
empty file would look like "nothing launched", which is a lie).
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

#: The sweep tools, and the chain each runs over. A chain the tool does not support is
#: skipped rather than erroring, because one unsupported pair must not lose the sweep.
SWEEPS = (
    ("gmgn_trending", "sol"),
    ("gmgn_new_tokens", "sol"),
    ("gmgn_about_to_bond", "sol"),
    ("gmgn_bonded", "sol"),
    ("gmgn_smart_money", "sol"),
    ("gmgn_kol_trades", "sol"),
)


def _session() -> str | None:
    """Open an MCP session and return its id, or None when the gateway is down.

    The gateway requires `initialize` -> `notifications/initialized` before any
    tools/call; without the id every call 400s with "Missing session ID". Doing the
    handshake once per sweep rather than per call keeps six sweeps to two round trips.
    """
    import urllib.request

    def _post(payload: dict, headers: dict) -> tuple[str, dict]:
        req = urllib.request.Request(
            "http://127.0.0.1:9130/mcp",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json",
                     "Accept": "application/json, text/event-stream", **headers},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode()
            return raw, dict(resp.headers)

    try:
        raw, headers = _post({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2024-11-05",
                       "capabilities": {},
                       "clientInfo": {"name": "rugbrain-gmgn-sweep", "version": "1"}},
        }, {})
    except OSError:
        return None
    sid = headers.get("mcp-session-id") or headers.get("Mcp-Session-Id")
    if not sid:
        return None
    try:
        _post({"jsonrpc": "2.0", "method": "notifications/initialized"}, {"mcp-session-id": sid})
    except OSError:
        pass
    del raw
    return sid


def _mcp_call(tool: str, arguments: dict, session: str) -> dict | list | None:
    """Call one mcp-jit tool within `session`, returning the decoded payload or None."""
    import urllib.request

    body = json.dumps({
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "tool_call",
                   "arguments": {"tool": f"gmgn.{tool}", "arguments": arguments}},
    }).encode()
    req = urllib.request.Request(
        "http://127.0.0.1:9130/mcp", data=body,
        headers={"Content-Type": "application/json",
                 "Accept": "application/json, text/event-stream",
                 "mcp-session-id": session},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode()
    except OSError:
        return None
    for line in raw.splitlines():
        if line.startswith("data:"):
            raw = line[5:].strip()
            break
    try:
        outer = json.loads(raw)
        text = outer["result"]["content"][0]["text"]
        inner = json.loads(text)
        return inner.get("result", inner)
    except (KeyError, IndexError, ValueError):
        return None


def _rows(payload: object) -> list[dict]:
    """Rows from whatever envelope a sweep tool returned."""
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        for key in ("data", "tokens", "items", "list", "rank", "result"):
            got = payload.get(key)
            if isinstance(got, list):
                return [r for r in got if isinstance(r, dict)]
    return []


#: Row keys that identify the token; whichever one this tool used is the mint.
_ID_KEYS = ("address", "token_address", "mint", "token", "contract")

#: Identity and label keys are not "facts" worth embedding.
_SKIP_KEYS = frozenset(_ID_KEYS) | {"symbol", "name"}


def _identity(row: dict) -> str | None:
    """The token's mint/address, whichever key this tool used."""
    for key in _ID_KEYS:
        if row.get(key):
            return str(row[key])
    return None


def _facts(row: dict) -> str:
    """Scalar fields rendered `k=v`, skipping identity and nested structure."""
    scalars = (k for k in sorted(row) if k not in _SKIP_KEYS
               and not isinstance(row[k], (dict, list)))
    return ", ".join(f"{k}={row[k]}" for k in scalars)


def _summarise(tool: str, chain: str, row: dict) -> dict | None:
    """One corpus line for one sweep row, or None when the row has no identity."""
    mint = _identity(row)
    if not mint:
        return None
    symbol = row.get("symbol") or row.get("name") or ""
    return {
        # deterministic per (tool, chain, mint): a re-sweep UPDATES this row
        "url": f"gmgn://{chain}/{mint}/{tool}",
        "title": f"{tool} {symbol} {mint} [{chain}]",
        "text": f"{tool} on {chain}: {symbol} {mint}\n{_facts(row)}",
    }



def _sweep_all(chains: list[str], session: str) -> tuple[list[dict], int]:
    """Run every sweep over every chain; (corpus lines, sweeps that answered)."""
    lines: list[dict] = []
    reached = 0
    for tool, _default in SWEEPS:
        for chain in chains:
            payload = _mcp_call(tool, {"chain": chain}, session)
            if payload is None:
                continue
            if isinstance(payload, dict) and payload.get("status") == "refused":
                print(f"  refused {tool}/{chain}: {str(payload.get('error'))[:70]}")
                continue
            reached += 1
            lines.extend(
                got for row in _rows(payload)
                if (got := _summarise(tool, chain, row))
            )
    return lines, reached


def _write(path: str, lines: list[dict]) -> None:
    """Write the snapshot as JSONL, one corpus line per row."""
    out = pathlib.Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(line, sort_keys=True) for line in lines) + "\n")
    print(f"wrote {out} ({len(lines)} lines) — ingest with scripts/ingest_gmgn_docs.py")


def main(argv: list[str] | None = None) -> int:
    """Run the sweep and write one JSONL snapshot."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="data/gmgn-sweep.jsonl")
    ap.add_argument("--chains", default="sol", help="comma-separated, default sol")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    session = _session()
    if session is None:
        print("UNKNOWN: the mcp-jit gateway did not accept a session")
        return 2

    chains = [c.strip() for c in args.chains.split(",") if c.strip()]
    lines, reached = _sweep_all(chains, session)
    if reached == 0:
        # A 429 is the common case and must NOT read as "nothing launched". MEASURED
        # 2026-11-29: the second sweep in a row was refused with
        # `blocked.ratelimit: HTTP 429 upstream`, and a script that wrote zero rows
        # would have put "no tokens today" into the corpus as a fact.
        print("UNKNOWN: no sweep tool answered — refusing to write an empty snapshot")
        print("        (a rate limit is not an empty market; re-run later)")
        return 2

    print(f"sweeps answered: {reached}/{len(SWEEPS) * len(chains)}; rows: {len(lines)}")
    if args.dry_run:
        for line in lines[:5]:
            print("  ", line["title"])
        return 0
    _write(args.out, lines)
    return 0


if __name__ == "__main__":
    sys.exit(main())
