"""Unit tests for Story 2.5 alerting rules, Alertmanager config, and threshold evaluation."""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx

from app.observability.alerts import (
    ObservabilitySnapshot,
    deliver_alert_webhook,
    evaluate_alerts,
    format_alertmanager_payload,
)
from app.observability.metrics import registered_metric_names

REPO_ROOT = Path(__file__).resolve().parents[4]
METRIC_NAME_RE = re.compile(r"\b(radio_atlas_[a-z0-9_]+)\b")


def _canonical_metric_base(name: str) -> str:
    for suffix in ("_bucket", "_count", "_sum", "_total", "_created"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def test_prometheus_alert_rules_reference_registered_metrics_and_required_alerts() -> None:
    alerts_cfg = (REPO_ROOT / "infra/observability/prometheus/alerts.yml").read_text(
        encoding="utf-8"
    )
    prom_cfg = (REPO_ROOT / "infra/observability/prometheus/prometheus.yml").read_text(
        encoding="utf-8"
    )
    am_cfg = (REPO_ROOT / "infra/observability/alertmanager/alertmanager.yml").read_text(
        encoding="utf-8"
    )
    compose_cfg = (REPO_ROOT / "docker-compose.observability.yml").read_text(encoding="utf-8")

    required_alerts = (
        "RadioAtlasAPIDown",
        "RadioAtlasAPIErrorRateWarning",
        "RadioAtlasAPIErrorRateCritical",
        "RadioAtlasAPIHighLatencyP95",
        "RadioAtlasSpotStorageGuardPaused",
        "RadioAtlasIngestionFailureSpike",
        "RadioAtlasJobConsecutiveFailuresWarning",
        "RadioAtlasJobConsecutiveFailuresCritical",
        "RadioAtlasAIProviderDegradation",
        "RadioAtlasAIDailyBudgetWarning",
        "RadioAtlasAIDailyBudgetExhausted",
        "RadioAtlasFrontendLCPDegraded",
        "RadioAtlasFrontendLowGlobeFPS",
    )
    for name in required_alerts:
        assert f"alert: {name}" in alerts_cfg

    known_metrics = registered_metric_names()
    rule_group_names = {
        "radio_atlas_api",
        "radio_atlas_ingestion",
        "radio_atlas_ai",
        "radio_atlas_frontend",
    }
    referenced = set(METRIC_NAME_RE.findall(alerts_cfg)) - rule_group_names
    assert referenced
    for metric in referenced:
        base = _canonical_metric_base(metric)
        assert base in known_metrics, f"Alert rule references unknown metric {metric} (base {base})"

    assert "/etc/prometheus/alerts.yml" in prom_cfg
    assert "alertmanager:9093" in prom_cfg
    assert "inhibit_rules:" in am_cfg
    assert 'severity="critical"' in am_cfg
    assert "prom/alertmanager:" in compose_cfg


def test_evaluate_alerts_returns_empty_for_healthy_snapshot() -> None:
    healthy = ObservabilitySnapshot(
        api_up=True,
        api_total_requests=200,
        api_5xx_requests=0,
        api_latency_p95_seconds=0.18,
        storage_guard_paused=False,
        ingestion_failures_by_provider={"noaa": 0, "psk_reporter": 0},
        job_consecutive_failures={"aggregation.hourly": 0},
        ai_total_requests=10,
        ai_provider_unavailable_requests=0,
        ai_budget_ratio=0.25,
        frontend_lcp_p75_ms=1450.0,
        frontend_globe_fps_p50=58.0,
    )
    assert evaluate_alerts(healthy) == []


def test_evaluate_alerts_fires_and_inhibits_api_ingestion_ai_and_frontend_rules() -> None:
    # API down inhibits API error rate & latency alerts.
    down = evaluate_alerts(
        ObservabilitySnapshot(
            api_up=False,
            api_total_requests=100,
            api_5xx_requests=50,
            api_latency_p95_seconds=5.0,
        )
    )
    assert [a.name for a in down] == ["RadioAtlasAPIDown"]

    # Critical API spike suppresses warning; critical budget exhaustion suppresses warning.
    degraded = evaluate_alerts(
        ObservabilitySnapshot(
            api_up=True,
            api_total_requests=100,
            api_5xx_requests=10,
            api_latency_p95_seconds=3.1,
            storage_guard_paused=True,
            ingestion_failures_by_provider={"noaa": 2},
            job_consecutive_failures={"retention": 3, "aggregation.hourly": 2},
            ai_total_requests=10,
            ai_provider_unavailable_requests=4,
            ai_budget_exhausted_requests=1,
            ai_budget_ratio=1.0,
            ai_output_rejected_requests=4,
            frontend_lcp_p75_ms=4500.0,
            frontend_globe_fps_p50=18.5,
        )
    )
    names = {a.name for a in degraded}
    assert names == {
        "RadioAtlasAPIErrorRateCritical",
        "RadioAtlasAPIHighLatencyP95",
        "RadioAtlasSpotStorageGuardPaused",
        "RadioAtlasIngestionFailureSpike",
        "RadioAtlasJobConsecutiveFailuresCritical",
        "RadioAtlasJobConsecutiveFailuresWarning",
        "RadioAtlasAIProviderDegradation",
        "RadioAtlasAIDailyBudgetExhausted",
        "RadioAtlasAIOutputRejectionSpike",
        "RadioAtlasFrontendLCPDegraded",
        "RadioAtlasFrontendLowGlobeFPS",
    }
    assert "RadioAtlasAPIErrorRateWarning" not in names
    assert "RadioAtlasAIDailyBudgetWarning" not in names


async def test_alertmanager_webhook_payload_and_delivery() -> None:
    fired = evaluate_alerts(
        ObservabilitySnapshot(
            storage_guard_paused=True,
            api_total_requests=50,
            api_5xx_requests=5,
        )
    )
    received: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        received.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"ok": True})

    status_code = await deliver_alert_webhook(
        "http://alerts.local/critical",
        fired,
        receiver="critical-webhook",
        transport=httpx.MockTransport(handler),
    )

    assert status_code == 200
    assert len(received) == 1
    payload = received[0]
    assert payload["version"] == "4"
    assert payload["receiver"] == "critical-webhook"
    assert payload["status"] == "firing"
    assert len(format_alertmanager_payload(fired)["alerts"]) == 2
