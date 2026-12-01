import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.analytics.anomalies.config import DEFAULT_SCORING_CONFIG
from app.api.dependencies import get_db
from app.infrastructure.database.models import AnomalyEvent, Provider, SolarCondition, Spot
from app.main import create_app

pytestmark = pytest.mark.integration

VERSION = DEFAULT_SCORING_CONFIG.version
DAY = datetime(2031, 3, 10, tzinfo=UTC)
HOUR = timedelta(hours=1)


def _event(
    bucket: datetime,
    *,
    anomaly_type: str,
    severity: str,
    dimension_type: str,
    dimension_key: str,
    score: float = 0.6,
    resolution: str = "hour",
    detector_version: str = VERSION,
) -> AnomalyEvent:
    return AnomalyEvent(
        id=uuid.uuid4(),
        bucket_start=bucket,
        bucket_end=bucket + (HOUR if resolution == "hour" else timedelta(days=1)),
        resolution=resolution,
        anomaly_type=anomaly_type,
        subtype=None,
        severity=severity,
        score=score,
        dimension_type=dimension_type,
        dimension_key=dimension_key,
        primary_metric="observation_count",
        direction="high",
        robust_z=5.0,
        detector_version=detector_version,
        baseline_version="seasonal-mad-v1.test",
        evidence={"explanation": "test", "signals": []},
    )


@pytest.fixture
def seeded(db_session: Session) -> dict[str, AnomalyEvent]:
    # Isolate from any rows already in the test database.
    db_session.execute(delete(AnomalyEvent))
    db_session.execute(delete(Spot))
    events = {
        "opening": _event(
            DAY + 14 * HOUR,
            anomaly_type="propagation",
            severity="major",
            dimension_type="band",
            dimension_key="band=10m|mode=FT8",
        ),
        "station": _event(
            DAY + 14 * HOUR,
            anomaly_type="station",
            severity="minor",
            dimension_type="station",
            dimension_key="callsign=K1ABC|direction=receiver",
            score=0.52,
        ),
        "storm": _event(
            DAY + 3 * HOUR,
            anomaly_type="solar",
            severity="critical",
            dimension_type="solar",
            dimension_key="observation_type=kp_index",
            score=1.0,
        ),
        "quiet": _event(
            DAY - timedelta(days=1),
            anomaly_type="propagation",
            severity="info",
            dimension_type="band",
            dimension_key="band=40m|mode=FT8",
            resolution="day",
            score=0.4,
        ),
        "old_version": _event(
            DAY + 14 * HOUR,
            anomaly_type="propagation",
            severity="major",
            dimension_type="band",
            dimension_key="band=10m|mode=FT8",
            detector_version="composite-v0.old",
        ),
    }
    db_session.add_all(events.values())

    spot_provider = Provider(name=f"spots-{uuid.uuid4()}", display_name="S", provider_type="spot")
    solar_provider = Provider(name=f"solar-{uuid.uuid4()}", display_name="N", provider_type="solar")
    db_session.add_all([spot_provider, solar_provider])
    db_session.flush()

    spots: list[dict[str, Any]] = [
        # Inside the opening bucket, matching band and mode.
        {"minutes": 14 * 60 + 5, "band": "10m", "mode": "FT8", "receiver": "K1ABC"},
        {"minutes": 14 * 60 + 30, "band": "10m", "mode": "FT8", "receiver": "W2XYZ"},
        # Same bucket, other mode or band: not part of the band event.
        {"minutes": 14 * 60 + 10, "band": "10m", "mode": "FT4", "receiver": "K1ABC"},
        {"minutes": 14 * 60 + 20, "band": "20m", "mode": "FT8", "receiver": "W2XYZ"},
        # Exactly at bucket_end: excluded (half-open).
        {"minutes": 15 * 60, "band": "10m", "mode": "FT8", "receiver": "K1ABC"},
    ]
    for index, spot in enumerate(spots):
        db_session.add(
            Spot(
                provider_id=spot_provider.id,
                sequence_number=index,
                sender_callsign="DX1A",
                receiver_callsign=spot["receiver"],
                mode=spot["mode"],
                band=spot["band"],
                snr_db=-10,
                observed_at=DAY + timedelta(minutes=spot["minutes"]),
            )
        )
    for minutes, value in ((3 * 60 + 10, 7.0), (3 * 60 + 40, 8.33), (4 * 60, 6.0)):
        db_session.add(
            SolarCondition(
                provider_id=solar_provider.id,
                observation_type="kp_index",
                observed_at=DAY + timedelta(minutes=minutes),
                value=value,
                unit=None,
                data={},
            )
        )
    db_session.flush()
    return events


@pytest.fixture
def client(db_session: Session) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    yield TestClient(app)


def _ids(response: Any) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()]


def test_lists_current_version_newest_first(
    client: TestClient, seeded: dict[str, AnomalyEvent]
) -> None:
    ids = _ids(client.get("/api/v1/anomalies"))

    # Same bucket: major before minor. The old detector version is excluded.
    assert ids == [
        str(seeded["opening"].id),
        str(seeded["station"].id),
        str(seeded["storm"].id),
        str(seeded["quiet"].id),
    ]


def test_filters_by_type_and_severity(client: TestClient, seeded: dict[str, AnomalyEvent]) -> None:
    by_type = _ids(client.get("/api/v1/anomalies", params={"anomaly_type": ["solar", "station"]}))
    exact = _ids(client.get("/api/v1/anomalies", params={"severity": ["minor", "info"]}))
    at_least = _ids(client.get("/api/v1/anomalies", params={"min_severity": "major"}))
    daily = _ids(client.get("/api/v1/anomalies", params={"resolution": "day"}))

    assert by_type == [str(seeded["station"].id), str(seeded["storm"].id)]
    assert exact == [str(seeded["station"].id), str(seeded["quiet"].id)]
    assert at_least == [str(seeded["opening"].id), str(seeded["storm"].id)]
    assert daily == [str(seeded["quiet"].id)]


def test_date_range_matches_overlapping_buckets(
    client: TestClient, seeded: dict[str, AnomalyEvent]
) -> None:
    # 03:30–04:00 overlaps the 03:00 storm bucket but not the 14:00 events.
    inside = _ids(
        client.get(
            "/api/v1/anomalies",
            params={"start_time": "2031-03-10T03:30:00Z", "end_time": "2031-03-10T04:00:00Z"},
        )
    )
    # The daily event covers all of the previous day and ends exactly at DAY.
    boundary = _ids(client.get("/api/v1/anomalies", params={"start_time": DAY.isoformat()}))

    assert inside == [str(seeded["storm"].id)]
    assert str(seeded["quiet"].id) not in boundary


def test_other_detector_version_on_request(
    client: TestClient, seeded: dict[str, AnomalyEvent]
) -> None:
    ids = _ids(client.get("/api/v1/anomalies", params={"detector_version": "composite-v0.old"}))

    assert ids == [str(seeded["old_version"].id)]


def test_event_links_to_source_spots(client: TestClient, seeded: dict[str, AnomalyEvent]) -> None:
    opening = seeded["opening"]
    body = client.get(f"/api/v1/anomalies/{opening.id}").json()

    link = body["source_observations"]
    assert link == {
        "kind": "spots",
        "href": f"/api/v1/anomalies/{opening.id}/observations",
        "start_time": "2031-03-10T14:00:00Z",
        "end_time": "2031-03-10T15:00:00Z",
        "filters": {"band": "10m", "mode": "FT8"},
        "retained": True,
    }

    observations = client.get(link["href"]).json()
    assert observations["kind"] == "spots"
    assert observations["retained"] is True
    assert observations["solar_conditions"] == []
    assert [(s["band"], s["mode"], s["observed_at"]) for s in observations["spots"]] == [
        ("10m", "FT8", "2031-03-10T14:05:00Z"),
        ("10m", "FT8", "2031-03-10T14:30:00Z"),
    ]


def test_station_event_links_to_its_direction(
    client: TestClient, seeded: dict[str, AnomalyEvent]
) -> None:
    body = client.get(f"/api/v1/anomalies/{seeded['station'].id}/observations").json()

    assert body["filters"] == {"callsign": "K1ABC", "direction": "receiver"}
    assert [(s["receiver_callsign"], s["mode"]) for s in body["spots"]] == [
        ("K1ABC", "FT8"),
        ("K1ABC", "FT4"),
    ]


def test_solar_event_links_to_kp_readings(
    client: TestClient, seeded: dict[str, AnomalyEvent]
) -> None:
    body = client.get(f"/api/v1/anomalies/{seeded['storm'].id}/observations").json()

    assert body["kind"] == "solar_conditions"
    assert body["spots"] == []
    assert [row["value"] for row in body["solar_conditions"]] == [7.0, 8.33]


def test_observations_paginate(client: TestClient, seeded: dict[str, AnomalyEvent]) -> None:
    href = f"/api/v1/anomalies/{seeded['opening'].id}/observations"

    first = client.get(href, params={"limit": 1}).json()["spots"]
    second = client.get(href, params={"limit": 1, "offset": 1}).json()["spots"]

    assert [s["observed_at"] for s in first + second] == [
        "2031-03-10T14:05:00Z",
        "2031-03-10T14:30:00Z",
    ]


def test_aged_out_spots_are_reported_not_retained(
    client: TestClient, seeded: dict[str, AnomalyEvent]
) -> None:
    quiet = seeded["quiet"]  # The day before the oldest retained spot.

    body = client.get(f"/api/v1/anomalies/{quiet.id}").json()
    observations = client.get(f"/api/v1/anomalies/{quiet.id}/observations").json()

    assert body["source_observations"]["retained"] is False
    assert observations["retained"] is False
    assert observations["spots"] == []


def test_unknown_anomaly_is_404(client: TestClient, seeded: dict[str, AnomalyEvent]) -> None:
    missing = uuid.uuid4()

    for path in (f"/api/v1/anomalies/{missing}", f"/api/v1/anomalies/{missing}/observations"):
        response = client.get(path)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "anomaly_not_found"
