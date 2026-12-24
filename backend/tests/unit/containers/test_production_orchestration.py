"""Unit tests verifying Phase 5 Story 4.3 production Docker orchestration (#210)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

REPO_ROOT = Path(__file__).resolve().parents[4]
PROD_COMPOSE = REPO_ROOT / "docker-compose.prod.yml"
PROD_NGINX = REPO_ROOT / "frontend" / "nginx.prod.conf"


def _load_compose() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(PROD_COMPOSE.read_text(encoding="utf-8"))
    return data


def test_production_compose_isolates_database_network_and_hides_db_ports() -> None:
    compose = _load_compose()
    networks = compose["networks"]
    assert networks["backend_net"]["internal"] is True
    assert "frontend_net" in networks

    services = compose["services"]
    db = services["db"]
    assert "ports" not in db
    assert db["networks"] == ["backend_net"]
    assert "radio_atlas_pgdata:/var/lib/postgresql/data" in db["volumes"]

    frontend = services["frontend"]
    assert frontend["networks"] == ["frontend_net"]


def test_production_compose_gates_api_and_worker_behind_migration_and_hardens_containers() -> None:
    compose = _load_compose()
    services = compose["services"]

    assert services["migrate"]["command"] == ["alembic", "upgrade", "head"]
    for svc_name in ("api", "worker"):
        depends = services[svc_name]["depends_on"]
        assert depends["db"]["condition"] == "service_healthy"
        assert depends["migrate"]["condition"] == "service_completed_successfully"

    for svc_name in ("migrate", "api", "worker", "frontend"):
        svc = services[svc_name]
        assert svc["read_only"] is True
        assert "ALL" in svc["cap_drop"]
        assert "no-new-privileges:true" in svc["security_opt"]


def test_production_compose_requires_postgres_password_and_defines_persistent_volumes() -> None:
    raw = PROD_COMPOSE.read_text(encoding="utf-8")
    assert "${POSTGRES_PASSWORD:?" in raw
    assert "radio_atlas_dev" not in raw

    compose = _load_compose()
    assert "radio_atlas_pgdata" in compose["volumes"]
    assert "radio_atlas_redis_data" in compose["volumes"]


def test_production_nginx_proxies_api_health_version_and_metrics() -> None:
    nginx = PROD_NGINX.read_text(encoding="utf-8")
    assert "proxy_pass http://api:8000;" in nginx
    assert "location = /health" in nginx
    assert "location = /version" in nginx
    assert "location = /metrics" in nginx
    assert "proxy_buffering off;" in nginx
