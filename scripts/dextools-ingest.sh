#!/usr/bin/env bash
# dextools-ingest — DEXTools API v2 → embed → Qdrant (hourly).
#
# WHY A TIMER AND NOT A MANUAL RUN
#   100k calls/month is ~3.3k/day. The default run is 2 chains x 2 families x 1
#   page = 4 calls, so hourly is ~96 calls/day — about 3% of the month's budget,
#   which leaves the rest for interactive use. A tighter interval would help
#   nothing: the data is "pools/tokens created in the last 24h" and does not change
#   meaningfully between two consecutive hours for the corpus's purpose.
#
# WHY HOURLY AND NOT 15 MINUTES
#   The corpus wants the durable form (a batch snapshot with its audit verdicts),
#   not a price tick. 15-minute runs would quadruple the spend for near-identical
#   documents, and the embedding lane is the expensive half of the pipeline.
#
# SECRETS
#   DEXTOOLS_API_KEY_FILE is read from the environment; the key is never a literal
#   here and never logged. RMI_SECRETS_FILE, when set, is sourced first.
#
#   systemctl start dextools-ingest.service     # manual run
#   journalctl -u dextools-ingest.service -f    # logs
set -euo pipefail

# ── Concurrency guard ────────────────────────────────────────────────
# Same shape as rmi-news-ingest: flock -n exits 0 (skip) when another run holds
# the lock, so a slow embedding lane cannot pile runs up behind it.
LOCK="${DEXTOOLS_INGEST_LOCK:-/tmp/dextools-ingest.lock}"
exec 200>"$LOCK"
if ! flock -n 200; then
  echo "dextools-ingest: another run holds $LOCK — skipping"
  exit 0
fi

# shellcheck source=/dev/null  # the path is deployment config, not a constant
if [ -r "${RMI_SECRETS_FILE:-}" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$RMI_SECRETS_FILE"
  set +a
fi

REPO="${RMI_REPO_ROOT:?set RMI_REPO_ROOT to the checkout path}"
cd "$REPO"

# The source reads DEXTOOLS_API_KEY_FILE (a path, never a value). Default it here
# so a timer with a bare environment still works.
export DEXTOOLS_API_KEY_FILE="${DEXTOOLS_API_KEY_FILE:?set DEXTOOLS_API_KEY_FILE to the key path}"
# 2 chains x 2 families x 1 page = 4 calls per run. Raise deliberately, not by
# accident: each extra page is +2 calls.
export DEXTOOLS_INGEST_CHAINS="${DEXTOOLS_INGEST_CHAINS:-ether,solana}"
export DEXTOOLS_INGEST_PAGES="${DEXTOOLS_INGEST_PAGES:-1}"

if [ ! -r "$DEXTOOLS_API_KEY_FILE" ]; then
  echo "dextools-ingest: cannot read $DEXTOOLS_API_KEY_FILE — refusing to run" >&2
  exit 1
fi

echo "dextools-ingest: chains=$DEXTOOLS_INGEST_CHAINS pages=$DEXTOOLS_INGEST_PAGES"
PYTHONPATH=src python3 -m rugbrain.ingest_sources --source dextools_api
echo "dextools-ingest: done"
