import uuid
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.analytics.anomalies.config import DEFAULT_SCORING_CONFIG
from app.main import create_app


def _client() -> TestClient:
    return TestClient(create_app())


def test_defaults_to_current_detector_version_and_no_filters() -> None:
    with patch("app.api.routes.anomalies.list_anomalies", return_value=[]) as list_anomalies:
        response = _client().get("/api/v1/anomalies")

    assert response.status_code == 200
    assert response.json() == []
    kwargs = list_anomalies.call_args.kwargs
    assert kwargs["detector_version"] == DEFAULT_SCORING_CONFIG.version
    assert kwargs["anomaly_types"] == ()
    assert kwargs["severities"] == ()
    assert kwargs["min_severity"] is None
    assert kwargs["limit"] == 100
    assert kwargs["offset"] == 0


def test_repeated_filters_are_forwarded() -> None:
    with patch("app.api.routes.anomalies.list_anomalies", return_value=[]) as list_anomalies:
        response = _client().get(
            "/api/v1/anomalies",
            params={
                "anomaly_type": ["propagation", "solar"],
                "severity": ["major", "critical"],
                "min_severity": "minor",
                "resolution": "day",
                "detector_version": "composite-v0.old",
            },
        )

    assert response.status_code == 200
    kwargs = list_anomalies.call_args.kwargs
    assert kwargs["anomaly_types"] == ["propagation", "solar"]
    assert kwargs["severities"] == ["major", "critical"]
    assert kwargs["min_severity"] == "minor"
    assert kwargs["resolution"] == "day"
    assert kwargs["detector_version"] == "composite-v0.old"


def test_unknown_type_or_severity_is_a_validation_error() -> None:
    client = _client()

    for params in ({"anomaly_type": "weather"}, {"severity": "huge"}, {"min_severity": "x"}):
        response = client.get("/api/v1/anomalies", params=params)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"


def test_inverted_time_range_is_rejected() -> None:
    response = _client().get(
        "/api/v1/anomalies",
        params={"start_time": "2026-11-21T00:00:00Z", "end_time": "2026-11-20T00:00:00Z"},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_time_range"


def test_limit_is_bounded() -> None:
    assert _client().get("/api/v1/anomalies", params={"limit": 501}).status_code == 422


def test_unknown_id_is_404() -> None:
    with patch("app.api.routes.anomalies.get_anomaly", return_value=None):
        response = _client().get(f"/api/v1/anomalies/{uuid.uuid4()}")

    assert response.status_code == 404
    assert response.json()["error"] == {
        "code": "anomaly_not_found",
        "message": "Anomaly not found",
    }


def test_malformed_id_is_a_validation_error() -> None:
    assert _client().get("/api/v1/anomalies/not-a-uuid").status_code == 422


def test_endpoints_are_documented() -> None:
    paths = _client().get("/openapi.json").json()["paths"]

    for path in (
        "/api/v1/anomalies",
        "/api/v1/anomalies/{anomaly_id}",
        "/api/v1/anomalies/{anomaly_id}/observations",
    ):
        assert paths[path]["get"]["summary"]
        assert "422" in paths[path]["get"]["responses"]
    parameters = {p["name"] for p in paths["/api/v1/anomalies"]["get"]["parameters"]}
    assert {"anomaly_type", "severity", "start_time", "end_time"} <= parameters
