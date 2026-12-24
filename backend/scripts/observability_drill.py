"""Repeatable observability verification and failure-injection drill CLI (Story 2.6).

Runs four deterministic checks offline and emits a JSON summary report:
1. Structured JSON log aggregation burst under concurrency (2,000 records).
2. End-to-end W3C traceparent propagation across HTTP -> worker job -> span correlation.
3. Live loopback HTTP alert firing and resolution webhook delivery.
4. Fault-injection check verifying graceful degradation when OTLP export fails.

Usage:
    cd backend
    RADIO_ATLAS_DATABASE_URL=postgresql+psycopg://radio_atlas:test@localhost:5432/test \\
      python -m scripts.observability_drill
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import sys
import threading
import time
from collections.abc import Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.logging.context import log_context
from app.logging.jobs import job_run
from app.logging.logger import REDACTED, JsonFormatter, get_logger
from app.main import create_app
from app.observability.alerts import (
    ObservabilitySnapshot,
    deliver_alert_webhook,
    evaluate_alerts,
)
from app.observability.tracing import configure_tracing, shutdown_tracing


class _BrokenExporter(SpanExporter):
    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        raise ConnectionError("Simulated telemetry outage")

    def shutdown(self) -> None:
        return None


async def _drill_log_load(count: int = 2000) -> dict[str, Any]:
    stream = io.StringIO()
    lock = threading.Lock()

    class LockedHandler(logging.StreamHandler[io.StringIO]):
        def emit(self, record: logging.LogRecord) -> None:
            line = self.format(record)
            with lock:
                self.stream.write(line + "\n")

    handler = LockedHandler(stream)
    handler.setFormatter(JsonFormatter(service="radio-atlas-drill", env="drill"))
    logger = logging.getLogger("scripts.observability_drill.load")
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.INFO)

    started = time.monotonic()
    workers = 20
    per_worker = count // workers

    async def emit(idx: int) -> None:
        with log_context(request_id=f"drill-{idx:03d}"):
            for seq in range(per_worker):
                logger.info(
                    "Drill log %d with Bearer secret-%03d",
                    seq,
                    idx,
                    extra={"worker": idx, "api_key": "sk-ant-drill-secret-9999"},
                )
                if seq % 25 == 0:
                    await asyncio.sleep(0)

    try:
        await asyncio.gather(*(emit(i) for i in range(workers)))
    finally:
        logger.handlers = []

    elapsed_ms = round((time.monotonic() - started) * 1000, 1)
    lines = stream.getvalue().splitlines()
    parsed = [json.loads(line) for line in lines]
    redacted_ok = all(
        r.get("api_key") == REDACTED and "secret-" not in r.get("message", "") for r in parsed
    )
    correlated_ok = all(r.get("request_id") == f"drill-{r['worker']:03d}" for r in parsed)
    passed = len(parsed) == count and redacted_ok and correlated_ok
    return {
        "passed": passed,
        "records_emitted": len(parsed),
        "elapsed_ms": elapsed_ms,
        "records_per_second": round(len(parsed) / max(elapsed_ms / 1000.0, 1e-6), 1),
        "redacted_ok": redacted_ok,
        "correlated_ok": correlated_ok,
    }


def _drill_trace_propagation() -> dict[str, Any]:
    exporter = InMemorySpanExporter()
    configure_tracing(
        service="radio-atlas-drill",
        env="drill",
        enabled=True,
        span_exporter=exporter,
        force=True,
    )
    app = create_app()
    job_logger = get_logger("scripts.observability_drill.job")

    @app.get("/api/v1/drill-trace")
    async def endpoint() -> dict[str, bool]:
        with job_run(job_logger, "drill.trace", operation="drill"):
            return {"ok": True}

    trace_id = "11112222333344445555666677778888"
    parent_id = "9999aaaabbbbcccc"
    response = TestClient(app).get(
        "/api/v1/drill-trace",
        headers={"traceparent": f"00-{trace_id}-{parent_id}-01"},
    )
    spans = exporter.get_finished_spans()
    names = sorted({s.name for s in spans})
    trace_ids = {format(s.context.trace_id, "032x") for s in spans}
    shutdown_tracing()
    passed = (
        response.status_code == 200
        and response.headers.get("traceparent", "").startswith(f"00-{trace_id}-")
        and trace_ids == {trace_id}
        and "job.drill.trace" in names
    )
    return {
        "passed": passed,
        "trace_id": trace_id,
        "span_names": names,
        "span_count": len(spans),
    }


async def _drill_alert_delivery() -> dict[str, Any]:
    received: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            received.append(json.loads(self.rfile.read(length).decode("utf-8")))
            self.send_response(200)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        alerts = evaluate_alerts(
            ObservabilitySnapshot(
                api_total_requests=100,
                api_5xx_requests=10,
                storage_guard_paused=True,
                job_consecutive_failures={"retention": 3},
                ai_total_requests=5,
                ai_provider_unavailable_requests=2,
            )
        )
        url = f"http://127.0.0.1:{port}/alerts"
        fire_code = await deliver_alert_webhook(url, alerts, status="firing")
        resolve_code = await deliver_alert_webhook(url, alerts, status="resolved")
    finally:
        server.shutdown()
        server.server_close()

    passed = fire_code == 200 and resolve_code == 200 and len(received) == 2
    return {
        "passed": passed,
        "alerts_fired": [a.name for a in alerts],
        "webhooks_delivered": len(received),
    }


def _drill_exporter_fault_tolerance() -> dict[str, Any]:
    configure_tracing(
        service="radio-atlas-drill",
        env="drill",
        enabled=True,
        span_exporter=_BrokenExporter(),
        force=True,
    )
    response = TestClient(create_app()).get("/health")
    shutdown_tracing()
    return {
        "passed": response.status_code == 200,
        "http_status": response.status_code,
    }


async def run_all_drills() -> dict[str, Any]:
    sections: dict[str, dict[str, Any]] = {
        "log_aggregation_under_load": await _drill_log_load(),
        "trace_propagation": _drill_trace_propagation(),
        "alert_firing_and_delivery": await _drill_alert_delivery(),
        "exporter_fault_tolerance": _drill_exporter_fault_tolerance(),
    }
    return {
        **sections,
        "all_passed": all(bool(section["passed"]) for section in sections.values()),
    }


def main() -> int:
    report = asyncio.run(run_all_drills())
    print(json.dumps(report, indent=2))
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
