"""Monitor the rejected-channel watchlist for shill campaigns -> scam_patterns_8b.

The news sweep deliberately excludes junk/promo/flagged channels; this ingester
does the opposite: it watches exactly those channels and records the posts that
trip the shill detector (alt_ingest_shill) as scam-intel in scam_patterns_8b.

2026-11-21: switched from Telethon (user session) to t.me/s/ web previews
(accountless). All watchlist channels are public — no session needed. This
keeps the main cryptorugmunch account completely isolated from ingestion.
Only the secondary @CryptoRugMunch account is used by tg-ingest for private
groups; this scanner never touches any Telegram account.

Read-only consumer — never posts.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as _dt
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import httpx

from rugbrain.embedder import get_embedder
from rugbrain.ingest_sources.alt_ingest_shill import analyze
from rugbrain.ingest_sources.tg_preview import parse_preview_page

WATCHLIST = Path(__file__).resolve().parents[1] / "data" / "alt_ingest_scam_watchlist.txt"
COLLECTION = "scam_patterns_8b"
QDRANT_URL = "http://127.0.0.1:6334"
UA = "Mozilla/5.0 (compatible; RugBrainScamWatch/1.0)"


def load_watchlist(path: Path) -> list[tuple[str, str, int]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) >= 2:
            rows.append(
                (parts[0], parts[1], int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0)
            )
    return rows


async def _fetch_channel(client: httpx.AsyncClient, handle: str, limit: int) -> list[dict]:
    """Fetch recent messages from a public channel via t.me/s/ (no auth)."""
    try:
        r = await client.get(f"https://t.me/s/{handle}", timeout=15.0, follow_redirects=True)
        if r.status_code != 200:
            return []
        msgs = parse_preview_page(r.text, handle)
        return msgs[:limit]
    except Exception:
        return []


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit-per-channel", type=int, default=15)
    ap.add_argument("--max-channels", type=int, default=30)
    ap.add_argument("--min-risk", type=int, default=2)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    rows = load_watchlist(WATCHLIST)[: args.max_channels]
    findings, scanned = [], 0
    headers = {"User-Agent": UA}

    async with httpx.AsyncClient(headers=headers, timeout=15.0, follow_redirects=True) as client:
        sem = asyncio.Semaphore(6)

        async def scan_channel(handle: str, reason: str, subs: int) -> None:
            nonlocal scanned
            async with sem:
                msgs = await _fetch_channel(client, handle, args.limit_per_channel)
                for msg in msgs:
                    text = (msg.get("text") or "").strip()
                    if not text:
                        continue
                    scanned += 1
                    sig = analyze(text, min_risk=args.min_risk)
                    if sig is None:
                        continue
                    findings.append(
                        {
                            "text": text[:4000],
                            "metadata": {
                                "kind": "shill_campaign",
                                "channel": handle,
                                "channel_reason": reason,
                                "channel_subscribers": subs,
                                "actor": "",
                                "forward_from": "",
                                "what": sig.promoted,
                                "why": sig.why,
                                "msg_id": int(msg.get("msg_id", 0)),
                                "date": str(msg.get("date", "")),
                                "risk": sig.risk,
                                "categories": list(sig.categories),
                                "reasons": list(sig.reasons),
                                "addresses": list(sig.addresses),
                                "tickers": list(sig.tickers),
                                "source": "tme_web_scam_watchlist",
                                "ingested_at": _dt.datetime.now(_dt.UTC).isoformat(),
                            },
                        }
                    )

        await asyncio.gather(*(scan_channel(h, r, s) for h, r, s in rows))

    print(f"channels={len(rows)} messages_scanned={scanned} shill_findings={len(findings)}")
    if findings and not args.dry_run:
        from qdrant_client import QdrantClient
        from qdrant_client.models import PointStruct

        embedder = get_embedder()
        texts = [f["text"] for f in findings]
        vectors = await embedder.embed(texts)
        qc = QdrantClient(url=QDRANT_URL, timeout=60)
        import uuid

        points = [
            PointStruct(
                id=str(
                    uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        f"shill:{f['metadata']['channel']}:{f['metadata']['msg_id']}",
                    )
                ),
                vector=v,
                payload=f,
            )
            for f, v in zip(findings, vectors, strict=True)
        ]
        qc.upsert(collection_name=COLLECTION, points=points, wait=True)
        print(f"upserted={len(points)} into={COLLECTION}")
        worst = sorted(findings, key=lambda f: -f["metadata"]["risk"])[:5]
        for f in worst:
            m = f["metadata"]
            print(
                f"  risk={m['risk']} cat={','.join(m['categories'])} ch={m['channel']} :: {f['text'][:70]}"
            )


asyncio.run(main())
