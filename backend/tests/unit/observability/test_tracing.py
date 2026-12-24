"""Unit tests for OpenTelemetry distributed tracing and log correlation (Story 2.3)."""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode

from app.api.errors import APIError
from app.logging.jobs import job_run
from app.logging.logger import JsonFormatter, get_logger
from app.main import create_app
from app.observability.tracing import configure_tracing, shutdown_tracing
from tests.unit.ai.guard.test_guard import STORY, Harness, answer, request

REPO_ROOT = Path(__file__).resolve().parents[4]


@pytest.fixture
def span_exporter() -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    configure_tracing(
        service="radio-atlas-test",
        env="test",
        enabled=True,
        span_exporter=exporter,
        force=True,
    )
    yield exporter
    exporter.clear()
    shutdown_tracing()


def test_api_tracing_propagates_w3c_traceparent_and_correlates_logs(
    span_exporter: InMemorySpanExporter,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app()
    route_logger = get_logger("tests.tracing.api")

    @app.get("/api/v1/test-traced/{slug}")
    async def traced(slug: str) -> dict[str, str]:
        route_logger.info("Handling traced request", extra={"slug": slug})
        return {"slug": slug}

    @app.get("/api/v1/test-traced-error")
    async def traced_error() -> None:
        raise APIError(status_code=503, code="down", message="Down")

    incoming_trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
    incoming_parent_id = "00f067aa0ba902b7"
    incoming_traceparent = f"00-{incoming_trace_id}-{incoming_parent_id}-01"

    client = TestClient(app)
    with caplog.at_level(logging.INFO):
        response = client.get(
            "/api/v1/test-traced/alpha",
            headers={
                "traceparent": incoming_traceparent,
                "X-Request-ID": "req-trace-42",
            },
        )
        err_response = client.get("/api/v1/test-traced-error")

    assert response.status_code == 200
    assert err_response.status_code == 503
    assert "traceparent" in response.headers
    assert response.headers["traceparent"].startswith(f"00-{incoming_trace_id}-")

    spans = span_exporter.get_finished_spans()
    ok_span = next(s for s in spans if s.name == "GET /api/v1/test-traced/{slug}")
    assert format(ok_span.context.trace_id, "032x") == incoming_trace_id
    assert ok_span.parent is not None
    assert format(ok_span.parent.span_id, "016x") == incoming_parent_id
    assert ok_span.kind is SpanKind.SERVER
    assert ok_span.attributes is not None
    assert ok_span.attributes["http.route"] == "/api/v1/test-traced/{slug}"
    assert ok_span.attributes["http.response.status_code"] == 200
    assert ok_span.attributes["radio_atlas.request_id"] == "req-trace-42"

    err_span = next(s for s in spans if s.name == "GET /api/v1/test-traced-error")
    assert err_span.status.status_code is StatusCode.ERROR

    # Verify JSON logs automatically carry the exact trace_id and span_id.
    formatter = JsonFormatter(service="radio-atlas-api", env="test")
    formatted = [json.loads(formatter.format(r)) for r in caplog.records]
    inner = next(r for r in formatted if r["message"] == "Handling traced request")
    assert inner["trace_id"] == incoming_trace_id
    assert len(inner["span_id"]) == 16
    assert inner["request_id"] == "req-trace-42"

    access = next(
        r
        for r in formatted
        if r.get("event") == "http_request" and r.get("path") == "/api/v1/test-traced/alpha"
    )
    assert access["trace_id"] == incoming_trace_id
    assert access["span_id"] == format(ok_span.context.span_id, "016x")
    assert access["request_id"] == "req-trace-42"


def test_job_run_emits_span_correlated_with_job_logs(
    span_exporter: InMemorySpanExporter,
) -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter(service="radio-atlas-ingestion", env="test"))
    logger = logging.getLogger("tests.tracing.job")
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.INFO)

    try:
        with job_run(logger, "aggregation.hourly", operation="aggregation"):
            logger.info("Processing hourly bucket")
    finally:
        logger.handlers = []

    spans = span_exporter.get_finished_spans()
    job_span = next(s for s in spans if s.name == "job.aggregation.hourly")
    assert job_span.attributes is not None
    assert job_span.attributes["job.operation"] == "aggregation"

    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert len(lines) == 3
    expected_trace = format(job_span.context.trace_id, "032x")
    expected_span = format(job_span.context.span_id, "016x")
    for line in lines:
        assert line["trace_id"] == expected_trace
        assert line["span_id"] == expected_span


async def test_ai_pipeline_emits_parent_and_attempt_spans_without_prompts(
    span_exporter: InMemorySpanExporter,
) -> None:
    harness = Harness([answer()])
    await harness.complete(request=request(template="qso_story@1"))

    spans = span_exporter.get_finished_spans()
    parent = next(s for s in spans if s.name == "ai.complete")
    attempt = next(s for s in spans if s.name == "ai.provider.attempt")

    assert attempt.kind is SpanKind.CLIENT
    assert attempt.parent is not None
    assert attempt.parent.span_id == parent.context.span_id
    assert attempt.context.trace_id == parent.context.trace_id
    assert parent.attributes is not None
    assert parent.attributes["ai.outcome"] == "completed"
    assert parent.attributes["ai.input_tokens"] == 2000
    assert parent.attributes["ai.output_tokens"] == 400
    # Privacy invariant: prompts and generated stories never enter span attributes.
    all_attr_text = json.dumps(dict(parent.attributes)) + json.dumps(dict(attempt.attributes or {}))
    assert "Explain the 20m opening" not in all_attr_text
    assert STORY not in all_attr_text


def test_tempo_config_and_compose_overlay() -> None:
    tempo_cfg = (REPO_ROOT / "infra/observability/tempo/tempo-config.yml").read_text(
        encoding="utf-8"
    )
    compose_cfg = (REPO_ROOT / "docker-compose.observability.yml").read_text(encoding="utf-8")

    assert "0.0.0.0:4318" in tempo_cfg
    assert "block_retention: 168h" in tempo_cfg
    assert "grafana/tempo:" in compose_cfg
