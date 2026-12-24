"""Unit tests for read-only /api/v1/sentinel/* endpoints (P2 ATLAS-104)."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from sentinel import (
    Availability,
    Freshness,
    InstrumentHealth,
    Integrity,
    PipelineStage,
    ReasonCode,
)
from sqlalchemy.exc import OperationalError

from app.api.dependencies import get_db
from app.api.routes.sentinel import _get_now, _get_repository
from app.main import create_app

NOW = datetime(2026, 12, 23, 18, 0, 0, tzinfo=UTC)


def _client_with_repo(repo: object, *, as_of: datetime = NOW) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: MagicMock()
    app.dependency_overrides[_get_repository] = lambda: repo
    app.dependency_overrides[_get_now] = lambda: as_of
    return TestClient(app)


def test_sentinel_status_empty_returns_unknown() -> None:
    repo = MagicMock()
    repo.list_current.return_value = []
    client = _client_with_repo(repo)

    res = client.get("/api/v1/sentinel/status")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "unknown"
    assert body["counts"]["total"] == 0
    assert body["policy_version"] == "2026.1"
    assert body["as_of"] == "2026-12-23T18:00:00Z"


def test_sentinel_status_projects_expired_heartbeat_to_unknown() -> None:
    stale_worker_check = NOW - timedelta(minutes=10)  # > 180s heartbeat TTL
    row = InstrumentHealth(
        instrument_id="noaa:solar_wind",
        source="noaa_swpc",
        stage=PipelineStage.COMMIT,
        checked_at=stale_worker_check,
        last_observation_at=stale_worker_check - timedelta(seconds=30),
        last_success_at=stale_worker_check,
        availability=Availability.REACHABLE,
        freshness=Freshness.CURRENT,
        integrity=Integrity.VALID,
        attempts=1,
        policy_version="2026.1",
    )
    repo = MagicMock()
    repo.list_current.return_value = [row]
    client = _client_with_repo(repo)

    res = client.get("/api/v1/sentinel/status")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "unknown"
    assert body["counts"]["expired_heartbeats"] == 1
    assert body["counts"]["unknown"] == 1
    inst = body["instruments"][0]
    assert inst["availability"] == "unknown"
    assert inst["freshness"] == "unknown"
    assert inst["integrity"] == "unknown"
    assert inst["heartbeat_expired"] is True
    assert inst["error_code"] == ReasonCode.HEARTBEAT_EXPIRED.value
    assert ReasonCode.HEARTBEAT_EXPIRED.value in inst["reasons"]


def test_sentinel_status_distinguishes_storage_guard_pause_from_healthy_transport() -> None:
    recent = NOW - timedelta(seconds=20)
    transport_ok = InstrumentHealth(
        instrument_id="psk:mqtt_stream",
        source="psk_reporter",
        stage=PipelineStage.TRANSPORT,
        checked_at=recent,
        last_observation_at=recent,
        last_success_at=recent,
        availability=Availability.REACHABLE,
        freshness=Freshness.CURRENT,
        integrity=Integrity.UNKNOWN,
        policy_version="2026.1",
    )
    guard_paused = InstrumentHealth(
        instrument_id="psk:mqtt_stream",
        source="psk_reporter",
        stage=PipelineStage.STORAGE_GUARD,
        checked_at=recent,
        last_observation_at=recent,
        availability=Availability.UNAVAILABLE,
        freshness=Freshness.CURRENT,
        integrity=Integrity.VALID,
        error_code=ReasonCode.STORAGE_GUARD_PAUSED.value,
        reasons=(ReasonCode.STORAGE_GUARD_PAUSED.value,),
        policy_version="2026.1",
    )
    repo = MagicMock()
    repo.list_current.return_value = [transport_ok, guard_paused]
    client = _client_with_repo(repo)

    res = client.get("/api/v1/sentinel/status")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "unavailable"
    assert body["counts"]["reachable"] == 1
    assert body["counts"]["unavailable"] == 1


def test_sentinel_history_rejects_naive_and_invalid_half_open_ranges() -> None:
    repo = MagicMock()
    client = _client_with_repo(repo)

    naive = client.get(
        "/api/v1/sentinel/instruments/noaa:solar_wind/history",
        params={"start_time": "2026-12-23T18:00:00"},
    )
    assert naive.status_code == 400
    assert naive.json()["error"]["code"] == "invalid_timestamp"

    inverted = client.get(
        "/api/v1/sentinel/instruments/noaa:solar_wind/history",
        params={
            "start_time": "2026-12-23T18:00:00Z",
            "end_time": "2026-12-23T18:00:00Z",
        },
    )
    assert inverted.status_code == 400
    assert inverted.json()["error"]["code"] == "invalid_time_range"


def test_sentinel_status_returns_503_envelope_when_storage_unavailable() -> None:
    repo = MagicMock()
    repo.list_current.side_effect = OperationalError("SELECT 1", {}, Exception("db down"))
    client = _client_with_repo(repo)

    res = client.get("/api/v1/sentinel/status")
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "sentinel_storage_unavailable"
