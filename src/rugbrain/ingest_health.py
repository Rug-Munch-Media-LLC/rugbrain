"""Ingest health surface: makes a silent ingest failure visible as degraded readiness."""

from __future__ import annotations

import logging
import time

from prometheus_client import Counter, Gauge

logger = logging.getLogger(__name__)

FAILURES_TOTAL = Counter(
    "rugbrain_ingest_failures_total", "Ingest failures by source and stage", ["source", "stage"]
)
SUCCESS_TOTAL = Counter("rugbrain_ingest_success_total", "Successful ingests by source", ["source"])
LAST_SUCCESS_TS = Gauge(
    "rugbrain_ingest_last_success_timestamp_seconds", "Unix ts of last successful ingest", ["source"]
)
SILENT_FAILURES = Gauge(
    "rugbrain_ingest_silent_failures", "Ingest exceptions suppressed since start", ["source"]
)

_FAILURE_COUNTS: dict[str, int] = {}


class IngestHealth:
    """Record every ingest outcome; a swallowed exception must never be invisible."""

    @staticmethod
    def failure(source: str, stage: str, error: BaseException) -> None:
        FAILURES_TOTAL.labels(source=source, stage=stage).inc()
        count = _FAILURE_COUNTS.get(source, 0) + 1
        _FAILURE_COUNTS[source] = count
        SILENT_FAILURES.labels(source=source).set(count)
        logger.error(
            "ingest_failure", extra={"source": source, "stage": stage, "error_type": type(error).__name__}
        )

    @staticmethod
    def success(source: str) -> None:
        SUCCESS_TOTAL.labels(source=source).inc()
        LAST_SUCCESS_TS.labels(source=source).set(time.time())

    @staticmethod
    def readiness() -> dict[str, object]:
        failures = dict(_FAILURE_COUNTS)
        return {
            "status": "degraded" if failures else "ok",
            "failures": failures,
            "total_failures": sum(failures.values()),
        }


def note(event: str, **fields: object) -> None:
    """Record a non-fatal ingest event.

    Added 2026-11-19. FIVE call sites already call ``ingest_health.note(...)`` —
    ``discord_scraper``, ``ingest_sources/discover_scam_channels``,
    ``ingest_sources/content_sources/parity``, ``podcast_ingester`` and
    ``youtube_ingester`` — but the function was never defined anywhere in history.
    Each call sits inside an ``except`` block, so instead of recording the failure
    the handler raised ``AttributeError`` and the ORIGINAL exception was lost: the
    inverted version of this module's own contract, "a swallowed exception must
    never be invisible".

    It is a MODULE-LEVEL function because that is how the call sites reach it
    (``ingest_health.note(...)``), not ``IngestHealth.note(...)``.

    Routes into the same counters and logger as ``IngestHealth.failure`` rather
    than inventing a second path. Severity comes from the event name: a dotted tail
    of ``failed``/``error``/``unparsed``/``refused`` counts as a failure.
    """
    tail = event.rsplit(".", 1)[-1].lower()
    is_failure = any(k in tail for k in ("fail", "error", "unparsed", "refused"))
    source = event.split(".", 2)[1] if event.count(".") >= 2 else event
    detail = " ".join(f"{k}={v}" for k, v in sorted(fields.items()))
    if is_failure:
        FAILURES_TOTAL.labels(source=source, stage=event).inc()
        count = _FAILURE_COUNTS.get(source, 0) + 1
        _FAILURE_COUNTS[source] = count
        SILENT_FAILURES.labels(source=source).set(count)
        logger.warning("ingest_note source=%s event=%s %s", source, event, detail)
    else:
        logger.info("ingest_note source=%s event=%s %s", source, event, detail)
