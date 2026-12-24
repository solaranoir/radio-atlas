"""PostgreSQL integration tests for /api/v1/sentinel/* endpoints (P2 ATLAS-104)."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sentinel import (
    Availability,
    Freshness,
    InstrumentHealth,
    Integrity,
    PipelineStage,
    ReasonCode,
)
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.api.routes.sentinel import _get_now
from app.main import create_app
from app.sentinel.repository import SentinelHealthRepository

pytestmark = pytest.mark.integration

BASE_NOW = datetime(2026, 12, 23, 18, 30, 0, tzinfo=UTC)


def test_sentinel_api_reads_persisted_state_history_and_incidents_from_postgres(
    db_session: Session,
) -> None:
    repo = SentinelHealthRepository()
    t0 = BASE_NOW - timedelta(minutes=2)
    t1 = BASE_NOW - timedelta(minutes=1)

    # Healthy NOAA solar wind
    repo.record_health(
        db_session,
        InstrumentHealth(
            instrument_id="noaa:solar_wind",
            source="noaa_swpc",
            stage=PipelineStage.COMMIT,
            checked_at=t0,
            last_observation_at=t0 - timedelta(seconds=30),
            last_success_at=t0,
            availability=Availability.REACHABLE,
            freshness=Freshness.CURRENT,
            integrity=Integrity.VALID,
            attempts=1,
            latency_ms=33.0,
            policy_version="2026.1",
        ),
    )
    # Healthy PSK transport + paused StorageGuard (P2 exit gate demonstration)
    repo.record_health(
        db_session,
        InstrumentHealth(
            instrument_id="psk:mqtt_stream",
            source="psk_reporter",
            stage=PipelineStage.TRANSPORT,
            checked_at=t1,
            last_observation_at=t1 - timedelta(seconds=5),
            last_success_at=t1,
            availability=Availability.REACHABLE,
            freshness=Freshness.CURRENT,
            integrity=Integrity.UNKNOWN,
            attempts=1,
            policy_version="2026.1",
        ),
    )
    repo.record_health(
        db_session,
        InstrumentHealth(
            instrument_id="psk:mqtt_stream",
            source="psk_reporter",
            stage=PipelineStage.STORAGE_GUARD,
            checked_at=t1,
            last_observation_at=t1,
            availability=Availability.UNAVAILABLE,
            freshness=Freshness.CURRENT,
            integrity=Integrity.VALID,
            attempts=1,
            error_code=ReasonCode.STORAGE_GUARD_PAUSED.value,
            detail="storage guard paused spot writes (30.50 / 30.00 GB)",
            reasons=(ReasonCode.STORAGE_GUARD_PAUSED.value,),
            policy_version="2026.1",
        ),
    )

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[_get_now] = lambda: BASE_NOW
    client = TestClient(app)

    status_res = client.get("/api/v1/sentinel/status")
    assert status_res.status_code == 200
    status_body = status_res.json()
    assert status_body["status"] == "unavailable"
    assert status_body["counts"]["total"] == 3
    assert status_body["counts"]["reachable"] == 2
    assert status_body["counts"]["unavailable"] == 1
    assert status_body["counts"]["expired_heartbeats"] == 0

    filtered = client.get("/api/v1/sentinel/instruments", params={"source": "psk_reporter"})
    assert filtered.status_code == 200
    by_stage = {i["stage"]: i for i in filtered.json()["items"]}
    assert by_stage["transport"]["availability"] == "reachable"
    assert by_stage["storage_guard"]["availability"] == "unavailable"
    assert by_stage["storage_guard"]["error_code"] == "storage_guard_paused"

    history = client.get(
        "/api/v1/sentinel/instruments/psk:mqtt_stream/history",
        params={"limit": 1, "offset": 0},
    )
    assert history.status_code == 200
    hist_body = history.json()
    assert len(hist_body["events"]) == 1
    assert hist_body["has_more"] is True
    assert len(hist_body["hourly"]) == 2

    incidents = client.get("/api/v1/sentinel/incidents")
    assert incidents.status_code == 200
    inc_items = incidents.json()["items"]
    assert len(inc_items) == 1
    assert inc_items[0]["stage"] == "storage_guard"
    assert inc_items[0]["error_code"] == "storage_guard_paused"

    # Advance reader clock 15 minutes with no new worker writes -> heartbeat expires to unknown
    app.dependency_overrides[_get_now] = lambda: BASE_NOW + timedelta(minutes=15)
    expired_res = client.get("/api/v1/sentinel/status")
    assert expired_res.status_code == 200
    expired_body = expired_res.json()
    assert expired_body["status"] == "unknown"
    assert expired_body["counts"]["expired_heartbeats"] == 3
    assert all(i["availability"] == "unknown" for i in expired_body["instruments"])
