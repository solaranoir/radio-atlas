"""The QSO Story API (Story 4.4), with a scripted model and in-memory storage."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.ai.evidence.models import EvidenceBundle, EvidenceSubject
from app.api.dependencies import get_db
from app.api.routes.qso_stories import enabled_settings, qso_story_service
from app.config import Settings
from app.main import create_app
from tests.unit.ai.evidence.test_evidence_models import (
    END,
    START,
    bundle,
)
from tests.unit.ai.stories.test_service import Harness, story_json

SALT = SecretStr("a-test-salt-of-some-length")


def settings(**overrides: Any) -> Settings:
    data: dict[str, Any] = {
        "radio_atlas_database_url": "postgresql://unused/db",
        "radio_atlas_qso_stories_enabled": True,
        "radio_atlas_visitor_hash_salt": SALT,
    }
    data.update(overrides)
    return Settings(**data)


class Api:
    def __init__(self, *responses: str, config: Settings | None = None) -> None:
        self.harness = Harness(*responses)
        self.app = create_app()
        self.app.dependency_overrides[enabled_settings] = lambda: config or settings()
        self.app.dependency_overrides[qso_story_service] = lambda: self.harness.service
        self.app.dependency_overrides[get_db] = lambda: MagicMock()
        self.client = TestClient(self.app)

    def create(self, body: dict[str, Any], **params: str) -> Any:
        return self.client.post("/api/v1/qso-stories", json=body, params=params)


WINDOW = {
    "type": "window",
    "start_time": START.isoformat(),
    "end_time": END.isoformat(),
    "band": "20m",
    "mode": "FT8",
}


@pytest.fixture
def api() -> Iterator[Api]:
    yield Api(story_json(), story_json(headline="Told again"))


def test_a_story_is_generated_for_a_window(api: Api) -> None:
    response = api.create({"subject": WINDOW})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "generated"
    story = body["story"]
    assert story["headline"] == "A geomagnetic storm reshaped 20m FT8 activity"
    assert [s["kind"] for s in story["sections"]] == ["observation", "explanation", "context"]
    first, second = (item["id"] for item in story["evidence"])
    explanation = story["sections"][1]
    assert explanation["citations"] == [second, first]
    assert explanation["sentences"][0] == {
        "text": "Kp reached 7 at 14:40 UTC.",
        "citations": [second],
    }
    assert story["evidence"][0]["statement"].startswith("20m FT8 had 41,230 reports")
    assert story["evidence"][0]["detail"] is None
    assert story["template"] == "qso_story@1"
    assert story["subject"]["band"] == "20m"
    assert body["reason"] is None and "Retry-After" not in response.headers


def test_the_same_event_is_served_from_storage(api: Api) -> None:
    first = api.create({"subject": WINDOW}).json()
    second = api.create({"subject": WINDOW}).json()

    assert second["status"] == "cached"
    assert second["story"]["id"] == first["story"]["id"]
    assert len(api.harness.provider.requests) == 1


def test_evidence_expands_on_demand(api: Api) -> None:
    created = api.create({"subject": WINDOW}, expand="evidence").json()
    detail = created["story"]["evidence"][0]["detail"]

    assert detail["metrics"][0] == {
        "name": "observation_count",
        "value": 41230,
        "unit": None,
        "expected": 28900.0,
    }
    assert detail["observations"]["kind"] == "spots"
    assert detail["observations"]["filters"]["band"] == "20m"

    story_id = created["story"]["id"]
    plain = api.client.get(f"/api/v1/qso-stories/{story_id}").json()
    expanded = api.client.get(f"/api/v1/qso-stories/{story_id}?expand=evidence").json()
    assert plain["evidence"][0]["detail"] is None
    assert expanded["evidence"][0]["detail"]["source"]["table"] == "analytics_band_hourly"


def test_get_returns_a_stored_story_and_404s_otherwise(api: Api) -> None:
    story_id = api.create({"subject": WINDOW}).json()["story"]["id"]

    found = api.client.get(f"/api/v1/qso-stories/{story_id}")
    missing = api.client.get(f"/api/v1/qso-stories/{uuid.uuid4()}")
    malformed = api.client.get("/api/v1/qso-stories/not-a-uuid")

    assert found.status_code == 200 and found.json()["id"] == story_id
    assert missing.status_code == 404
    assert missing.json() == {
        "error": {"code": "qso_story_not_found", "message": "QSO Story not found"}
    }
    assert malformed.status_code == 422
    assert len(api.harness.provider.requests) == 1


def test_regeneration_and_its_limit() -> None:
    api = Api(story_json(), story_json(headline="Told again"), story_json())
    first = api.create({"subject": WINDOW}).json()["story"]

    again = api.create({"subject": WINDOW, "regenerate": True}).json()
    for _ in range(2):
        api.create({"subject": WINDOW, "regenerate": True})
    limited = api.create({"subject": WINDOW, "regenerate": True})

    assert again["status"] == "generated"
    assert again["story"]["id"] != first["id"]
    body = limited.json()
    assert body["status"] == "previous" and body["reason"] == "rate_limited"
    assert body["story"] is not None and body["message"]
    assert int(limited.headers["Retry-After"]) == body["retry_after_seconds"] > 0


def test_no_evidence_returns_the_gaps_without_a_story() -> None:
    api = Api(story_json())

    def empty(subject: EvidenceSubject, built_at: datetime) -> EvidenceBundle:
        return bundle(
            [],
            subject=subject,
            built_at=built_at,
            gaps=[{"kind": "band_activity", "reason": "No 20m FT8 reports in the window."}],
        )

    api.harness.service._build_bundle = empty

    body = api.create({"subject": WINDOW}).json()

    assert body["status"] == "unavailable"
    assert body["story"] is None
    assert body["evidence"] == []
    assert body["gaps"] == [
        {"kind": "band_activity", "reason": "No 20m FT8 reports in the window."}
    ]
    assert body["reason"] == "insufficient_evidence"
    assert api.harness.provider.requests == []


def test_stories_for_anomalies_use_the_stored_event(api: Api) -> None:
    event = MagicMock(
        id=uuid.UUID("6f1c0a52-8d3e-5b7a-9c41-2e8f0d6b3a17"),
        bucket_start=START,
        bucket_end=END,
        dimension_type="band",
        dimension_key="band=20m|mode=FT8",
    )
    with patch("app.api.routes.qso_stories.get_anomaly", return_value=event):
        body = api.create({"anomaly_id": str(event.id)}).json()

    subject = body["story"]["subject"]
    assert subject["type"] == "anomaly"
    assert subject["anomaly_id"] == str(event.id)
    assert (subject["band"], subject["mode"]) == ("20m", "FT8")


def test_unknown_anomalies_are_404(api: Api) -> None:
    with patch("app.api.routes.qso_stories.get_anomaly", return_value=None):
        response = api.create({"anomaly_id": str(uuid.uuid4())})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "anomaly_not_found"
    assert api.harness.provider.requests == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"anomaly_id": str(uuid.uuid4()), "subject": WINDOW},
        {"subject": {**WINDOW, "start_time": "2026-11-20T14:00:00"}},
        {"subject": {**WINDOW, "end_time": START.isoformat()}},
        {"subject": {**WINDOW, "end_time": (START + timedelta(days=8)).isoformat()}},
        {"subject": {**WINDOW, "end_time": (datetime.now(UTC) + timedelta(hours=1)).isoformat()}},
        {"subject": {**WINDOW, "type": "anomaly"}},
        {"subject": WINDOW, "style": "poem"},
    ],
)
def test_invalid_requests_are_422(api: Api, body: dict[str, Any]) -> None:
    response = api.create(body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert api.harness.provider.requests == []


def test_stories_are_off_unless_enabled() -> None:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: MagicMock()
    client = TestClient(app)
    with patch(
        "app.api.routes.qso_stories.get_settings",
        return_value=settings(radio_atlas_qso_stories_enabled=False),
    ):
        created = client.post("/api/v1/qso-stories", json={"subject": WINDOW})
        fetched = client.get(f"/api/v1/qso-stories/{uuid.uuid4()}")

    for response in (created, fetched):
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "qso_stories_unavailable"


def test_stories_are_refused_without_a_visitor_salt() -> None:
    api = Api(story_json(), config=settings(radio_atlas_visitor_hash_salt=None))

    response = api.create({"subject": WINDOW})

    assert response.status_code == 503
    assert api.harness.provider.requests == []


def test_the_openapi_schema_lists_the_endpoints(api: Api) -> None:
    paths = api.client.get("/openapi.json").json()["paths"]

    assert set(paths["/api/v1/qso-stories"]) == {"post"}
    assert set(paths["/api/v1/qso-stories/{story_id}"]) == {"get"}
