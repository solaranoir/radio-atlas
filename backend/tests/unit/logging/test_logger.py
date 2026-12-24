"""Tests for standardized JSON logging, redaction, context propagation, and pipeline config."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

from app.api.errors import APIError
from app.config import get_settings
from app.ingestion.worker import configure_worker_logging
from app.logging.context import clear_log_context, get_log_context, log_context
from app.logging.jobs import job_run
from app.logging.logger import REDACTED, JsonFormatter, configure_logging, get_logger, redact_text
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[4]


def _make_record(
    message: str = "hello",
    *,
    level: int = logging.INFO,
    logger_name: str = "app.test",
    extra: dict[str, object] | None = None,
) -> logging.LogRecord:
    record = logging.LogRecord(
        name=logger_name,
        level=level,
        pathname=__file__,
        lineno=1,
        msg=message,
        args=(),
        exc_info=None,
    )
    if extra:
        for key, value in extra.items():
            setattr(record, key, value)
    return record


def test_json_formatter_emits_standard_envelope() -> None:
    formatter = JsonFormatter(service="radio-atlas-api", env="production")
    payload = json.loads(formatter.format(_make_record("ready", extra={"operation": "startup"})))

    assert payload["level"] == "INFO"
    assert payload["service"] == "radio-atlas-api"
    assert payload["env"] == "production"
    assert payload["logger"] == "app.test"
    assert payload["message"] == "ready"
    assert payload["operation"] == "startup"
    assert "timestamp" in payload


def test_json_formatter_redacts_sensitive_keys_and_preserves_token_counts() -> None:
    formatter = JsonFormatter(service="radio-atlas-api", env="production")
    record = _make_record(
        "Connecting to postgresql+psycopg://admin:supersecret@db:5432/atlas "
        "with Bearer abcdef123456",
        extra={
            "api_key": "sk-ant-1234567890abcdef",
            "authorization": "Bearer secret-token-value",
            "database_url": "postgresql://user:pass@host:5432/db",
            "nested": {
                "password": "hidden",
                "salt": "0123456789abcdef",
                "safe": "visible",
            },
            "input_tokens": 2000,
            "output_tokens": 400,
            "max_tokens": 1500,
        },
    )
    payload = json.loads(formatter.format(record))

    assert "supersecret" not in payload["message"]
    assert "abcdef123456" not in payload["message"]
    assert REDACTED in payload["message"]
    assert payload["api_key"] == REDACTED
    assert payload["authorization"] == REDACTED
    assert payload["database_url"] == REDACTED
    assert payload["nested"] == {
        "password": REDACTED,
        "salt": REDACTED,
        "safe": "visible",
    }
    assert payload["input_tokens"] == 2000
    assert payload["output_tokens"] == 400
    assert payload["max_tokens"] == 1500


def test_redact_text_scrubs_provider_keys_and_urls() -> None:
    raw = "key=sk-ant-api03-abcdefgh1234 gh=ghp_1234567890abcdef db=postgres://u:p@h/d"
    scrubbed = redact_text(raw)

    assert "abcdefgh1234" not in scrubbed
    assert "1234567890abcdef" not in scrubbed
    assert ":p@" not in scrubbed
    assert scrubbed.count(REDACTED) == 3


def test_json_formatter_redacts_secrets_in_exception_tracebacks() -> None:
    formatter = JsonFormatter(service="radio-atlas-api", env="production")
    try:
        raise RuntimeError("Failed with Bearer topsecret987654")
    except RuntimeError:
        exc_info = sys.exc_info()

    record = logging.LogRecord(
        name="app.test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="boom",
        args=(),
        exc_info=exc_info,
    )
    payload = json.loads(formatter.format(record))

    assert "topsecret987654" not in payload["exception"]
    assert REDACTED in payload["exception"]


def test_log_context_propagates_and_restores_cleanly() -> None:
    clear_log_context()
    formatter = JsonFormatter(service="radio-atlas-api", env="test")

    with log_context(request_id="req-123", operation="http"):
        with log_context(operation="db_query"):
            inner = json.loads(formatter.format(_make_record("inner")))
            assert inner["request_id"] == "req-123"
            assert inner["operation"] == "db_query"
        outer = json.loads(formatter.format(_make_record("outer")))
        assert outer["request_id"] == "req-123"
        assert outer["operation"] == "http"

    assert get_log_context() == {}


async def test_log_context_is_isolated_between_async_tasks() -> None:
    formatter = JsonFormatter(service="radio-atlas-api", env="test")

    async def worker(req_id: str) -> str:
        with log_context(request_id=req_id):
            await asyncio.sleep(0.01)
            payload = json.loads(formatter.format(_make_record("task")))
            return str(payload["request_id"])

    first, second = await asyncio.gather(worker("req-a"), worker("req-b"))
    assert (first, second) == ("req-a", "req-b")


def test_json_formatter_correlates_active_opentelemetry_span() -> None:
    formatter = JsonFormatter(service="radio-atlas-api", env="production")
    span_ctx = SpanContext(
        trace_id=0x0123456789ABCDEF0123456789ABCDEF,
        span_id=0x0123456789ABCDEF,
        is_remote=False,
        trace_flags=TraceFlags(TraceFlags.SAMPLED),
    )

    with trace.use_span(NonRecordingSpan(span_ctx), end_on_exit=False):
        payload = json.loads(formatter.format(_make_record("traced")))

    assert payload["trace_id"] == "0123456789abcdef0123456789abcdef"
    assert payload["span_id"] == "0123456789abcdef"


def test_job_run_propagates_run_id_to_nested_logs() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter(service="radio-atlas-ingestion", env="production"))
    job_logger = logging.getLogger("tests.nested.job")
    helper_logger = logging.getLogger("tests.nested.helper")
    job_logger.handlers = [handler]
    helper_logger.handlers = [handler]
    job_logger.propagate = False
    helper_logger.propagate = False
    job_logger.setLevel(logging.INFO)
    helper_logger.setLevel(logging.INFO)

    try:
        with job_run(job_logger, "retention", operation="retention"):
            helper_logger.info("Deleting expired batch", extra={"batch_size": 1000})
    finally:
        job_logger.handlers = []
        helper_logger.handlers = []

    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert len(lines) == 3
    started, nested, completed = lines
    assert nested["service"] == "radio-atlas-ingestion"
    assert nested["run_id"] == started["run_id"] == completed["run_id"]
    assert nested["job"] == "retention"
    assert nested["operation"] == "retention"
    assert nested["batch_size"] == 1000


def test_configure_logging_writes_to_stdout_and_normalizes_uvicorn() -> None:
    root = logging.getLogger()
    saved_handlers = list(root.handlers)
    saved_level = root.level
    uvicorn_access = logging.getLogger("uvicorn.access")
    uvicorn_access.addHandler(logging.NullHandler())
    uvicorn_access.propagate = False

    try:
        configure_logging(
            level="WARNING",
            service="radio-atlas-api",
            env="staging",
            force=True,
        )
        assert root.level == logging.WARNING
        assert len(root.handlers) == 1
        handler = root.handlers[0]
        assert isinstance(handler, logging.StreamHandler)
        assert handler.stream is sys.stdout
        assert isinstance(handler.formatter, JsonFormatter)
        assert handler.formatter.service == "radio-atlas-api"
        assert handler.formatter.env == "staging"
        assert uvicorn_access.handlers == []
        assert uvicorn_access.propagate is True
    finally:
        root.handlers = saved_handlers
        root.setLevel(saved_level)


def test_configure_worker_logging_sets_worker_service(monkeypatch: pytest.MonkeyPatch) -> None:
    root = logging.getLogger()
    saved_handlers = list(root.handlers)
    saved_level = root.level
    monkeypatch.setenv("RADIO_ATLAS_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("RADIO_ATLAS_ENV", "production")
    monkeypatch.delenv("RADIO_ATLAS_SERVICE_NAME", raising=False)
    get_settings.cache_clear()

    try:
        root.handlers = []
        configure_worker_logging()
        assert root.level == logging.DEBUG
        assert len(root.handlers) == 1
        formatter = root.handlers[0].formatter
        assert isinstance(formatter, JsonFormatter)
        assert formatter.service == "radio-atlas-ingestion"
        assert formatter.env == "production"
    finally:
        root.handlers = saved_handlers
        root.setLevel(saved_level)
        get_settings.cache_clear()


def test_request_id_middleware_correlates_inner_logs_and_logs_access(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app()
    route_logger = get_logger("tests.api.correlation")

    @app.get("/api/v1/test-correlated")
    async def correlated() -> dict[str, bool]:
        route_logger.info("Inside route handler", extra={"operation": "test_route"})
        return {"ok": True}

    @app.get("/api/v1/test-api-warn")
    async def api_warn() -> None:
        raise APIError(status_code=400, code="bad_input", message="Bad input")

    client = TestClient(app)
    with caplog.at_level(logging.DEBUG):
        ok_resp = client.get("/api/v1/test-correlated", headers={"X-Request-ID": "req-corr-1"})
        warn_resp = client.get("/api/v1/test-api-warn", headers={"X-Request-ID": "req-warn-2"})
        health_resp = client.get("/health", headers={"X-Request-ID": "req-health-3"})

    assert ok_resp.status_code == 200
    assert warn_resp.status_code == 400
    assert health_resp.status_code == 200

    formatter = JsonFormatter(service="radio-atlas-api", env="development")
    formatted = [json.loads(formatter.format(r)) for r in caplog.records]

    inner = [
        r
        for r in formatted
        if r["logger"] == "tests.api.correlation" and r["message"] == "Inside route handler"
    ]
    assert len(inner) == 1
    assert inner[0]["request_id"] == "req-corr-1"

    access_logs = [r for r in formatted if r.get("event") == "http_request"]
    by_path = {r["path"]: r for r in access_logs}
    assert by_path["/api/v1/test-correlated"]["level"] == "INFO"
    assert by_path["/api/v1/test-correlated"]["status_code"] == 200
    assert by_path["/api/v1/test-correlated"]["request_id"] == "req-corr-1"
    assert by_path["/api/v1/test-api-warn"]["level"] == "WARNING"
    assert by_path["/api/v1/test-api-warn"]["status_code"] == 400
    assert by_path["/health"]["level"] == "DEBUG"


def test_centralized_logging_pipeline_configs_and_saved_queries() -> None:
    loki_cfg = (REPO_ROOT / "infra/observability/loki/loki-config.yml").read_text(encoding="utf-8")
    promtail_cfg = (REPO_ROOT / "infra/observability/promtail/promtail-config.yml").read_text(
        encoding="utf-8"
    )
    compose_cfg = (REPO_ROOT / "docker-compose.observability.yml").read_text(encoding="utf-8")
    saved_queries = json.loads(
        (REPO_ROOT / "infra/observability/logging/saved-queries.json").read_text(encoding="utf-8")
    )

    assert "retention_enabled: true" in loki_cfg
    assert "retention_period: 720h" in loki_cfg
    assert "allow_structured_metadata: true" in loki_cfg
    assert "retention_stream:" in loki_cfg

    assert "http://loki:3100/loki/api/v1/push" in promtail_cfg
    assert "structured_metadata:" in promtail_cfg
    assert "request_id:" in promtail_cfg
    assert "trace_id:" in promtail_cfg

    assert "grafana/loki:" in compose_cfg
    assert "grafana/promtail:" in compose_cfg

    queries = saved_queries["queries"]
    ids = {q["id"] for q in queries}
    assert {
        "api-5xx-errors",
        "request-correlation",
        "trace-correlation",
        "worker-job-failures",
        "storage-guard-paused",
        "ai-alerts-and-budget",
    }.issubset(ids)
    for query in queries:
        assert query["logql"]
        assert query["render_search"]
