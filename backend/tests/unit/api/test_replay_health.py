from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_db, get_replay_session_service
from app.main import create_app
from app.replay.monitoring import replay_monitor

COUNTS = ({"paused": 3, "playing": 1, "completed": 2}, 2)


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: MagicMock()
    yield TestClient(app)


def test_healthy_replay_returns_200_with_counts(client: TestClient) -> None:
    replay_monitor.stream_opened()
    replay_monitor.record_frame(0.012, 40)

    with patch("app.api.routes.health.count_replay_sessions", return_value=COUNTS):
        response = client.get("/health/replay")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "healthy"
    assert body["reasons"] == []
    assert body["open_streams"] == 1
    assert body["sessions"] == {
        "total": 6,
        "by_state": {"paused": 3, "playing": 1, "completed": 2},
        "active": 2,
        "active_window_seconds": 300,
    }
    assert body["frames"]["count"] == 1
    assert body["frames"]["latency_p95_ms"] == 12.0
    assert body["errors"]["streams_opened"] == 1


def test_unhealthy_replay_returns_503_with_reasons(client: TestClient) -> None:
    for _ in range(20):
        replay_monitor.record_request(500)

    with patch("app.api.routes.health.count_replay_sessions", return_value=COUNTS):
        response = client.get("/health/replay")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "unhealthy"
    assert body["reasons"] == ["error rate 100.0% over 20 operations (threshold 5%)"]
    assert body["errors"]["server_errors"] == 20


def test_unreadable_sessions_return_503(client: TestClient) -> None:
    with patch("app.api.routes.health.count_replay_sessions", side_effect=RuntimeError("db down")):
        response = client.get("/health/replay")

    assert response.status_code == 503
    assert response.json()["sessions"] is None
    assert response.json()["reasons"] == ["replay sessions could not be read from the database"]


def test_replay_requests_are_counted_by_outcome(client: TestClient) -> None:
    service = MagicMock()
    service.get_session.return_value = None
    service.create_session.side_effect = ValueError("start_time must be before end_time")
    app = client.app
    app.dependency_overrides[get_replay_session_service] = lambda: service  # type: ignore[attr-defined]

    client.get("/api/v1/replay/sessions/missing")
    client.post(
        "/api/v1/replay/sessions",
        json={"start_time": "2026-11-29T01:00:00Z", "end_time": "2026-11-29T00:00:00Z"},
    )
    client.get("/health")

    errors = replay_monitor.snapshot().errors
    assert (errors.requests, errors.client_errors, errors.server_errors) == (2, 2, 0)


def test_unhandled_replay_errors_count_as_server_errors(client: TestClient) -> None:
    service = MagicMock()
    service.get_session.side_effect = RuntimeError("database unavailable")
    client.app.dependency_overrides[get_replay_session_service] = lambda: service  # type: ignore[attr-defined]
    failing = TestClient(client.app, raise_server_exceptions=False)

    assert failing.get("/api/v1/replay/sessions/any").status_code == 500

    errors = replay_monitor.snapshot().errors
    assert (errors.requests, errors.server_errors) == (1, 1)
