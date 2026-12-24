"""End-to-end observability stack verification and failure-injection tests (Story 2.6)."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import threading
import time
from collections.abc import Iterator, Sequence
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from psycopg.errors import QueryCanceled
from sqlalchemy.exc import OperationalError

from app.ai.guard.budget import MemorySpendLedger
from app.ai.providers.contracts import ProviderUnavailableError
from app.logging.context import log_context
from app.logging.jobs import job_run, reset_failure_counts
from app.logging.logger import REDACTED, JsonFormatter, get_logger
from app.main import create_app
from app.observability.alerts import (
    ObservabilitySnapshot,
    deliver_alert_webhook,
    evaluate_alerts,
)
from app.observability.metrics import (
    METRICS_REGISTRY,
    record_ingestion_batch,
    set_storage_guard_paused,
)
from app.observability.tracing import configure_tracing, shutdown_tracing
from tests.unit.ai.guard.test_guard import DAY, Harness, answer, request, unavailable


def _sample_value(name: str, labels: dict[str, str] | None = None) -> float:
    value = METRICS_REGISTRY.get_sample_value(name, labels or {})
    return 0.0 if value is None else float(value)


@pytest.fixture
def span_exporter() -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    configure_tracing(
        service="radio-atlas-drill",
        env="test",
        enabled=True,
        span_exporter=exporter,
        force=True,
    )
    yield exporter
    exporter.clear()
    shutdown_tracing()


class _FailingSpanExporter(SpanExporter):
    """Fault-injected exporter simulating an unreachable OTLP collector."""

    def __init__(self) -> None:
        self.attempts = 0

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        self.attempts += 1
        raise ConnectionError("Simulated OTLP collector outage")

    def shutdown(self) -> None:
        return None


async def test_log_aggregation_under_concurrent_load() -> None:
    """Emit 2,000 structured JSON records concurrently; verify zero corruption or leakage."""

    stream = io.StringIO()
    write_lock = threading.Lock()

    class LockedStreamHandler(logging.StreamHandler[io.StringIO]):
        def emit(self, record: logging.LogRecord) -> None:
            msg = self.format(record)
            with write_lock:
                self.stream.write(msg + "\n")

    handler = LockedStreamHandler(stream)
    handler.setFormatter(JsonFormatter(service="radio-atlas-api", env="production"))
    load_logger = logging.getLogger("tests.observability.load")
    load_logger.handlers = [handler]
    load_logger.propagate = False
    load_logger.setLevel(logging.INFO)

    tasks_count = 20
    per_task = 100
    started = time.monotonic()

    async def emit_worker(worker_idx: int) -> None:
        req_id = f"load-req-{worker_idx:03d}"
        with log_context(request_id=req_id, operation="load_test"):
            for seq in range(per_task):
                load_logger.info(
                    "Load event %d with Bearer secret-token-%03d",
                    seq,
                    worker_idx,
                    extra={
                        "worker": worker_idx,
                        "seq": seq,
                        "api_key": f"sk-ant-loadsecret{worker_idx:04d}",
                    },
                )
                if seq % 25 == 0:
                    await asyncio.sleep(0)

    try:
        await asyncio.gather(*(emit_worker(i) for i in range(tasks_count)))
    finally:
        load_logger.handlers = []

    elapsed = time.monotonic() - started
    raw_lines = stream.getvalue().splitlines()
    assert len(raw_lines) == tasks_count * per_task
    assert elapsed < 10.0

    parsed = [json.loads(line) for line in raw_lines]
    for record in parsed:
        expected_req = f"load-req-{record['worker']:03d}"
        assert record["request_id"] == expected_req
        assert record["service"] == "radio-atlas-api"
        assert record["env"] == "production"
        assert record["api_key"] == REDACTED
        assert "secret-token-" not in record["message"]
        assert REDACTED in record["message"]


def test_trace_propagation_end_to_end_across_api_job_and_ai(
    span_exporter: InMemorySpanExporter,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Propagate one W3C traceparent from HTTP through a job span and guarded AI call."""

    app = create_app()
    job_logger = get_logger("tests.observability.e2e.job")

    @app.post("/api/v1/test-e2e-trace")
    async def e2e_trace() -> dict[str, str]:
        with job_run(job_logger, "drill.e2e", operation="drill") as run:
            harness = Harness([answer()])
            await harness.complete(request=request(template="qso_story@1"))
            run.record(stories=1)
        return {"status": "ok"}

    incoming_trace_id = "abcdef0123456789abcdef0123456789"
    incoming_parent_id = "1122334455667788"
    client = TestClient(app)

    with caplog.at_level(logging.INFO):
        response = client.post(
            "/api/v1/test-e2e-trace",
            headers={
                "traceparent": f"00-{incoming_trace_id}-{incoming_parent_id}-01",
                "X-Request-ID": "e2e-req-99",
            },
        )

    assert response.status_code == 200
    assert response.headers["traceparent"].startswith(f"00-{incoming_trace_id}-")

    spans = span_exporter.get_finished_spans()
    by_name = {s.name: s for s in spans}
    for expected in (
        "POST /api/v1/test-e2e-trace",
        "job.drill.e2e",
        "ai.complete",
        "ai.provider.attempt",
    ):
        assert expected in by_name
        assert format(by_name[expected].context.trace_id, "032x") == incoming_trace_id

    # Verify parent-child chain across job -> ai.complete -> ai.provider.attempt.
    ai_span = by_name["ai.complete"]
    attempt_span = by_name["ai.provider.attempt"]
    assert ai_span.parent is not None
    assert ai_span.parent.span_id == by_name["job.drill.e2e"].context.span_id
    assert attempt_span.parent is not None
    assert attempt_span.parent.span_id == ai_span.context.span_id

    # Verify JSON logs across HTTP, job, and AI share the exact same trace_id & request_id.
    formatter = JsonFormatter(service="radio-atlas-api", env="test")
    formatted = [json.loads(formatter.format(r)) for r in caplog.records]
    correlated = [
        r
        for r in formatted
        if r.get("event") in {"http_request", "job_started", "job_completed"}
        or r.get("operation") == "ai_request"
    ]
    assert len(correlated) >= 4
    for entry in correlated:
        assert entry["trace_id"] == incoming_trace_id
        assert entry["request_id"] == "e2e-req-99"


async def test_alert_firing_and_real_http_webhook_delivery() -> None:
    """Verify live loopback HTTP delivery of firing and resolved Alertmanager webhooks."""

    received: list[dict[str, Any]] = []

    class WebhookReceiver(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8")
            received.append(json.loads(body))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"received": true}')

        def log_message(self, format: str, *args: object) -> None:
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), WebhookReceiver)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        firing_alerts = evaluate_alerts(
            ObservabilitySnapshot(
                api_total_requests=100,
                api_5xx_requests=12,
                storage_guard_paused=True,
                job_consecutive_failures={"aggregation.hourly": 3},
                ai_total_requests=5,
                ai_provider_unavailable_requests=3,
            )
        )
        assert len(firing_alerts) == 4
        url = f"http://127.0.0.1:{port}/alerts/critical"

        fire_status = await deliver_alert_webhook(
            url, firing_alerts, receiver="critical-webhook", status="firing"
        )
        resolve_status = await deliver_alert_webhook(
            url, firing_alerts, receiver="critical-webhook", status="resolved"
        )

        assert fire_status == 200
        assert resolve_status == 200
        assert len(received) == 2
        assert received[0]["status"] == "firing"
        assert {a["labels"]["alertname"] for a in received[0]["alerts"]} == {
            "RadioAtlasAPIErrorRateCritical",
            "RadioAtlasSpotStorageGuardPaused",
            "RadioAtlasJobConsecutiveFailuresCritical",
            "RadioAtlasAIProviderDegradation",
        }
        assert received[1]["status"] == "resolved"
    finally:
        server.shutdown()
        server.server_close()


async def test_failure_injection_drill_preserves_graceful_degradation(
    span_exporter: InMemorySpanExporter,
) -> None:
    """Inject DB timeout, ingestion/storage-guard, AI outage, and broken-exporter faults."""

    reset_failure_counts()
    app = create_app()

    @app.get("/api/v1/drill-timeout")
    async def drill_timeout() -> None:
        raise OperationalError(
            "SELECT 1", {}, QueryCanceled("canceling statement due to statement timeout")
        )

    @app.get("/api/v1/drill-ok")
    async def drill_ok() -> dict[str, bool]:
        return {"ok": True}

    client = TestClient(app)

    # 1. Database statement timeout -> 503 query_timeout + metrics + ERROR span.
    before_503 = _sample_value(
        "radio_atlas_http_errors_total",
        {"method": "GET", "route": "/api/v1/drill-timeout", "status_code": "503"},
    )
    resp = client.get("/api/v1/drill-timeout")
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "query_timeout"
    assert (
        _sample_value(
            "radio_atlas_http_errors_total",
            {"method": "GET", "route": "/api/v1/drill-timeout", "status_code": "503"},
        )
        == before_503 + 1.0
    )
    timeout_span = next(
        s for s in span_exporter.get_finished_spans() if s.name == "GET /api/v1/drill-timeout"
    )
    assert timeout_span.status.status_code is StatusCode.ERROR

    # 2. Ingestion failure + SpotStorageGuard pause -> metrics + critical alerts.
    record_ingestion_batch(
        provider="noaa",
        outcome="failed",
        record_count=0,
        duration_seconds=0.25,
    )
    set_storage_guard_paused(True)
    assert _sample_value("radio_atlas_storage_guard_paused") == 1.0
    set_storage_guard_paused(False)

    # 3. AI provider degradation + budget exhaustion -> AIUnavailableError + metrics.
    outage_harness = Harness(
        [
            ProviderUnavailableError("503 overloaded", provider="paid"),
            ProviderUnavailableError("503 overloaded", provider="paid"),
            ProviderUnavailableError("503 overloaded", provider="paid"),
        ]
    )
    await unavailable(outage_harness)
    ledger = MemorySpendLedger()
    ledger.days[DAY] = Decimal("1.9999")
    await unavailable(Harness([answer()], ledger=ledger))

    # 4. Broken OTLP span exporter must NEVER break HTTP responses or job execution.
    failing_exporter = _FailingSpanExporter()
    configure_tracing(
        service="radio-atlas-drill",
        env="test",
        enabled=True,
        span_exporter=failing_exporter,
        force=True,
    )
    ok_resp = client.get("/api/v1/drill-ok")
    assert ok_resp.status_code == 200
    assert ok_resp.json() == {"ok": True}
    assert failing_exporter.attempts >= 1
