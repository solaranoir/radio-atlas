"""Unit tests for Prometheus metrics collection and frontend RUM ingestion (Story 2.2)."""

from __future__ import annotations

import logging
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.errors import APIError
from app.config import get_settings
from app.logging.jobs import job_run, reset_failure_counts
from app.main import create_app
from app.observability.metrics import (
    METRICS_REGISTRY,
    record_ai_request,
    record_ingestion_batch,
    registered_metric_names,
    set_ai_budget_ratio,
    set_storage_guard_paused,
)

REPO_ROOT = Path(__file__).resolve().parents[4]


def _sample_value(name: str, labels: dict[str, str] | None = None) -> float:
    value = METRICS_REGISTRY.get_sample_value(name, labels or {})
    return 0.0 if value is None else float(value)


def test_metrics_endpoint_exposes_api_latency_and_error_rates() -> None:
    app = create_app()

    @app.get("/api/v1/test-metrics-ok/{item_id}")
    async def ok_route(item_id: str) -> dict[str, str]:
        return {"item_id": item_id}

    @app.get("/api/v1/test-metrics-err")
    async def err_route() -> None:
        raise APIError(status_code=502, code="upstream_failed", message="Upstream failed")

    client = TestClient(app)
    before_ok = _sample_value(
        "radio_atlas_http_requests_total",
        {"method": "GET", "route": "/api/v1/test-metrics-ok/{item_id}", "status_class": "2xx"},
    )
    before_err = _sample_value(
        "radio_atlas_http_errors_total",
        {"method": "GET", "route": "/api/v1/test-metrics-err", "status_code": "502"},
    )

    assert client.get("/api/v1/test-metrics-ok/42").status_code == 200
    assert client.get("/api/v1/test-metrics-err").status_code == 502

    after_ok = _sample_value(
        "radio_atlas_http_requests_total",
        {"method": "GET", "route": "/api/v1/test-metrics-ok/{item_id}", "status_class": "2xx"},
    )
    after_err = _sample_value(
        "radio_atlas_http_errors_total",
        {"method": "GET", "route": "/api/v1/test-metrics-err", "status_code": "502"},
    )
    assert after_ok == before_ok + 1.0
    assert after_err == before_err + 1.0
    assert _sample_value("radio_atlas_http_requests_in_flight", {"method": "GET"}) == 0.0

    scrape = client.get("/metrics")
    assert scrape.status_code == 200
    assert "text/plain" in scrape.headers["content-type"]
    assert "radio_atlas_http_request_duration_seconds_bucket" in scrape.text
    # Path parameters never leak into Prometheus labels.
    assert "/api/v1/test-metrics-ok/42" not in scrape.text


def test_metrics_endpoint_respects_bearer_token_and_disable_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RADIO_ATLAS_METRICS_TOKEN", "scrape-secret-123")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        assert client.get("/metrics").status_code == 401
        assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
        ok = client.get("/metrics", headers={"Authorization": "Bearer scrape-secret-123"})
        assert ok.status_code == 200
        assert "radio_atlas_http_requests" in ok.text
    finally:
        get_settings.cache_clear()

    monkeypatch.setenv("RADIO_ATLAS_METRICS_ENABLED", "false")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        assert client.get("/metrics").status_code == 404
    finally:
        get_settings.cache_clear()


def test_ingestion_and_job_metrics_record_throughput_failures_and_recovery() -> None:
    reset_failure_counts()
    before_persisted = _sample_value(
        "radio_atlas_ingestion_records_total",
        {"provider": "psk_reporter", "outcome": "persisted"},
    )
    record_ingestion_batch(
        provider="psk_reporter",
        outcome="persisted",
        record_count=125,
        duration_seconds=0.042,
    )
    set_storage_guard_paused(True)
    assert (
        _sample_value(
            "radio_atlas_ingestion_records_total",
            {"provider": "psk_reporter", "outcome": "persisted"},
        )
        == before_persisted + 125.0
    )
    assert _sample_value("radio_atlas_storage_guard_paused") == 1.0
    set_storage_guard_paused(False)
    assert _sample_value("radio_atlas_storage_guard_paused") == 0.0

    logger = logging.getLogger("tests.metrics.jobs")
    with pytest.raises(RuntimeError), job_run(logger, "metrics.demo", operation="aggregation"):
        raise RuntimeError("boom")
    assert _sample_value("radio_atlas_job_consecutive_failures", {"job": "metrics.demo"}) == 1.0

    with job_run(logger, "metrics.demo", operation="aggregation"):
        pass
    assert _sample_value("radio_atlas_job_consecutive_failures", {"job": "metrics.demo"}) == 0.0
    assert (
        _sample_value(
            "radio_atlas_job_runs_total",
            {"job": "metrics.demo", "operation": "aggregation", "outcome": "completed"},
        )
        >= 1.0
    )


def test_ai_usage_and_cost_metrics_track_tokens_spend_and_budget_ratio() -> None:
    before_cost = _sample_value(
        "radio_atlas_ai_cost_usd_total",
        {"purpose": "qso_story", "provider": "anthropic", "model": "claude-haiku-5-5"},
    )
    before_in = _sample_value(
        "radio_atlas_ai_tokens_total",
        {
            "purpose": "qso_story",
            "provider": "anthropic",
            "model": "claude-haiku-5-5",
            "direction": "input",
        },
    )

    record_ai_request(
        purpose="qso_story",
        provider="anthropic",
        model="claude-haiku-5-5",
        outcome="completed",
        input_tokens=6000,
        output_tokens=1500,
        cost_usd=Decimal("0.0014"),
        duration_seconds=1.85,
    )
    set_ai_budget_ratio(
        provider="anthropic",
        spent_usd=Decimal("1.60"),
        budget_usd=Decimal("2.00"),
    )

    assert _sample_value(
        "radio_atlas_ai_cost_usd_total",
        {"purpose": "qso_story", "provider": "anthropic", "model": "claude-haiku-5-5"},
    ) == pytest.approx(before_cost + 0.0014)
    assert (
        _sample_value(
            "radio_atlas_ai_tokens_total",
            {
                "purpose": "qso_story",
                "provider": "anthropic",
                "model": "claude-haiku-5-5",
                "direction": "input",
            },
        )
        == before_in + 6000.0
    )
    assert _sample_value("radio_atlas_ai_budget_ratio", {"provider": "anthropic"}) == pytest.approx(
        0.8
    )


def test_frontend_rum_endpoint_ingests_and_validates_samples(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = TestClient(create_app())
    before = _sample_value(
        "radio_atlas_frontend_rum_events_total",
        {"kind": "web_vital", "view": "globe"},
    )

    response = client.post(
        "/api/v1/observability/rum",
        json={
            "samples": [
                {"kind": "web_vital", "metric_name": "LCP", "view": "globe", "value": 1650.5},
                {"kind": "cls", "view": "globe", "value": 0.04},
                {"kind": "fps", "view": "globe", "value": 58.2},
                {
                    "kind": "api_call",
                    "view": "statistics",
                    "endpoint_group": "statistics",
                    "outcome": "ok",
                    "value": 210.0,
                },
            ]
        },
    )
    assert response.status_code == 202
    assert response.json() == {"accepted": 4}
    assert (
        _sample_value(
            "radio_atlas_frontend_rum_events_total",
            {"kind": "web_vital", "view": "globe"},
        )
        == before + 1.0
    )

    # Rejects missing metric_name for web_vital and rejects unknown labels.
    bad = client.post(
        "/api/v1/observability/rum",
        json={"samples": [{"kind": "web_vital", "view": "globe", "value": 100}]},
    )
    assert bad.status_code == 422

    monkeypatch.setenv("RADIO_ATLAS_RUM_ENABLED", "false")
    get_settings.cache_clear()
    try:
        disabled = TestClient(create_app()).post(
            "/api/v1/observability/rum",
            json={"samples": [{"kind": "fps", "view": "globe", "value": 60}]},
        )
        assert disabled.status_code == 503
    finally:
        get_settings.cache_clear()


def test_prometheus_config_and_canonical_metric_catalog() -> None:
    prom_cfg = (REPO_ROOT / "infra/observability/prometheus/prometheus.yml").read_text(
        encoding="utf-8"
    )
    compose_cfg = (REPO_ROOT / "docker-compose.observability.yml").read_text(encoding="utf-8")

    assert "job_name: radio-atlas-api" in prom_cfg
    assert "job_name: radio-atlas-ingestion" in prom_cfg
    assert "prom/prometheus:" in compose_cfg

    expected = {
        "radio_atlas_http_requests",
        "radio_atlas_http_errors",
        "radio_atlas_http_request_duration_seconds",
        "radio_atlas_http_requests_in_flight",
        "radio_atlas_ingestion_records",
        "radio_atlas_ingestion_batch_duration_seconds",
        "radio_atlas_storage_guard_paused",
        "radio_atlas_job_runs",
        "radio_atlas_job_duration_seconds",
        "radio_atlas_job_consecutive_failures",
        "radio_atlas_ai_requests",
        "radio_atlas_ai_tokens",
        "radio_atlas_ai_cost_usd",
        "radio_atlas_ai_latency_seconds",
        "radio_atlas_ai_budget_ratio",
        "radio_atlas_frontend_web_vital_ms",
        "radio_atlas_frontend_cls_score",
        "radio_atlas_frontend_globe_fps",
        "radio_atlas_frontend_api_duration_ms",
        "radio_atlas_frontend_rum_events",
    }
    assert expected.issubset(registered_metric_names())
