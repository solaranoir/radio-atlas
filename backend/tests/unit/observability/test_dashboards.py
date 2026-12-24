"""Validation tests for Story 2.4 Grafana dashboard JSONs and provisioning."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.observability.metrics import registered_metric_names

REPO_ROOT = Path(__file__).resolve().parents[4]
DASHBOARDS_DIR = REPO_ROOT / "infra/observability/grafana/dashboards"
EXPECTED_DASHBOARDS = {
    "api-health.json": "radio-atlas-api-health",
    "ingestion-and-jobs.json": "radio-atlas-ingestion-jobs",
    "ai-usage-and-cost.json": "radio-atlas-ai-usage-cost",
    "frontend-performance.json": "radio-atlas-frontend-perf",
}
VALID_DATASOURCE_UIDS = frozenset({"prometheus", "loki", "tempo"})
METRIC_NAME_RE = re.compile(r"\b(radio_atlas_[a-z0-9_]+)\b")


def _canonical_metric_base(name: str) -> str:
    for suffix in ("_bucket", "_count", "_sum", "_total", "_created"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def test_all_four_dashboards_are_valid_and_reference_registered_metrics() -> None:
    known_metrics = registered_metric_names()
    seen_uids: set[str] = set()

    for filename, expected_uid in EXPECTED_DASHBOARDS.items():
        path = DASHBOARDS_DIR / filename
        assert path.exists(), f"Missing dashboard: {filename}"
        dashboard: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))

        assert dashboard["uid"] == expected_uid
        assert dashboard["uid"] not in seen_uids
        seen_uids.add(dashboard["uid"])
        assert dashboard["schemaVersion"] >= 39
        assert dashboard["title"].startswith("Radio Atlas")

        panels: list[dict[str, Any]] = dashboard["panels"]
        assert len(panels) >= 4
        panel_ids = [panel["id"] for panel in panels]
        assert len(panel_ids) == len(set(panel_ids)), f"Duplicate panel IDs in {filename}"

        for panel in panels:
            ds_uid = panel["datasource"]["uid"]
            assert ds_uid in VALID_DATASOURCE_UIDS, f"Unknown datasource {ds_uid} in {filename}"
            targets = panel.get("targets", [])
            assert targets, f"Panel {panel['title']} in {filename} has no targets"

            if ds_uid == "prometheus":
                for target in targets:
                    expr = target["expr"]
                    referenced = METRIC_NAME_RE.findall(expr)
                    assert referenced, (
                        f"PromQL target in {filename} references no Radio Atlas metric"
                    )
                    for metric in referenced:
                        base = _canonical_metric_base(metric)
                        assert base in known_metrics, (
                            f"Dashboard {filename} references unregistered metric {metric} "
                            f"(base: {base})"
                        )


def test_grafana_provisioning_and_compose_wire_datasources_and_dashboards() -> None:
    ds_cfg = (
        REPO_ROOT / "infra/observability/grafana/provisioning/datasources/datasources.yml"
    ).read_text(encoding="utf-8")
    dash_cfg = (
        REPO_ROOT / "infra/observability/grafana/provisioning/dashboards/dashboards.yml"
    ).read_text(encoding="utf-8")
    compose_cfg = (REPO_ROOT / "docker-compose.observability.yml").read_text(encoding="utf-8")

    for uid in ("uid: prometheus", "uid: loki", "uid: tempo"):
        assert uid in ds_cfg
    assert "derivedFields:" in ds_cfg
    assert "tracesToLogsV2:" in ds_cfg
    assert "/var/lib/grafana/dashboards" in dash_cfg
    assert "grafana/grafana:" in compose_cfg
