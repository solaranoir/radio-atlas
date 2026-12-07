"""The forecast API against Postgres and the real forecast engine (Story 6.3).

Rollups are seeded in the test's transaction. The API's sessions are pointed
at that transaction, so nothing is committed.
"""

from collections.abc import Iterator
from contextlib import nullcontext
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.forecast.cache import ForecastCache
from app.forecast.service import (
    ForecastService,
    default_models,
    get_forecast_cache,
    load_from_database,
)
from app.main import create_app
from tests.integration.analytics.test_evidence_scenarios import DAY, HOUR, Seed

pytestmark = pytest.mark.integration

NOW = DAY + 10 * HOUR + timedelta(minutes=20)  # The 09:00 hour is the last complete.
THROUGH = DAY + 10 * HOUR
DAYS = 30


def tenm(hour: datetime) -> int:
    """10m FT8: 40,000 an hour from 12:00 to 17:00 UTC, 800 otherwise."""

    return 40_000 if 12 <= hour.hour < 18 else 800


@pytest.fixture
def seed(db_session: Session) -> Seed:
    seed = Seed(db_session)
    for n in range(DAYS * 24):
        hour = THROUGH - (n + 1) * HOUR
        seed.band(hour, "10m", "FT8", tenm(hour))
        seed.band(hour, "15m", "FT8", 20_000)
        if 18 <= hour.hour < 21:
            seed.station(hour, "K1ABC", "sender", 6)
    # Not yet complete at NOW: must not be used.
    seed.band(THROUGH, "10m", "FT8", 9_999_999)
    seed.solar(THROUGH - 3 * HOUR, "kp_index", 2.0)
    seed.flush()
    return seed


@pytest.fixture
def client(db_session: Session, seed: Seed) -> Iterator[TestClient]:
    cache = ForecastCache(
        ForecastService(
            default_models(), default="seasonal_baseline", load=load_from_database, now=lambda: NOW
        ),
        now=lambda: NOW,
    )
    app = create_app()
    app.dependency_overrides[get_forecast_cache] = lambda: cache
    shared = lambda: nullcontext(db_session)  # noqa: E731
    with (
        patch("app.api.routes.forecasts.create_session", shared),
        patch("app.forecast.service.create_session", shared),
    ):
        yield TestClient(app)


def by_label(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f["target"]["label"]: f for f in body["forecasts"]}


def test_bands_are_forecast_from_their_rollups(client: TestClient) -> None:
    response = client.get("/api/v1/forecasts/bands")

    assert response.status_code == 200
    body = response.json()
    forecasts = by_label(body)
    assert set(forecasts) == {"10m FT8", "15m FT8"}
    assert body["unavailable"] == []

    ten = forecasts["10m FT8"]
    assert ten["data_through"] == "2031-05-12T10:00:00Z"  # Rollups before 10:00.
    assert ten["opening_threshold"] == 10_000  # A quarter of the 40,000 peak.
    hours = {h["start"][11:13]: h for h in ten["hours"]}
    assert len(ten["hours"]) == 24
    assert hours["14"]["opening_probability"] > 0.9
    assert hours["02"]["opening_probability"] < 0.1
    # The incomplete 10:00 row of 9,999,999 was never read.
    assert hours["10"]["activity"]["expected"] == 800
    assert hours["14"]["confidence"]["level"] == "high"


def test_a_flat_band_is_open_every_hour(client: TestClient) -> None:
    fifteen = by_label(client.get("/api/v1/forecasts/bands", params={"band": "15m"}).json())

    hours = fifteen["15m FT8"]["hours"]
    assert all(h["opening_probability"] > 0.9 for h in hours)


def test_stations_are_forecast_from_their_rollups(client: TestClient) -> None:
    body = client.get(
        "/api/v1/forecasts/stations", params={"callsign": "k1abc", "horizon_hours": 48}
    ).json()

    [forecast] = body["forecasts"]
    probabilities = {h["start"][:13]: h["opening_probability"] for h in forecast["hours"]}
    assert len(probabilities) == 48
    assert probabilities["2031-05-12T19"] > 0.9
    assert probabilities["2031-05-13T03"] < 0.1


def test_bands_not_ingested_and_stations_never_heard(client: TestClient) -> None:
    band = client.get("/api/v1/forecasts/bands", params={"band": "160m"}).json()
    station = client.get(
        "/api/v1/forecasts/stations", params={"callsign": "K1ABC", "direction": "receiver"}
    ).json()

    assert band["forecasts"] == station["forecasts"] == []
    assert band["unavailable"][0]["message"] == (
        "No reports for 160m FT8 in the 30 days before the forecast"
    )
    assert station["unavailable"][0]["target"]["label"] == "K1ABC (receiver)"


def test_persistence_repeats_yesterday(client: TestClient) -> None:
    body = client.get(
        "/api/v1/forecasts/bands", params={"band": "10m", "model": "persistence"}
    ).json()

    forecast = body["forecasts"][0]
    assert forecast["model"] == {"name": "persistence", "version": "persistence-v2"}
    assert all(h["activity"] is None for h in forecast["hours"])
    opened = [h["start"][11:13] for h in forecast["hours"] if h["opening_probability"] == 1]
    assert opened == ["12", "13", "14", "15", "16", "17"]


def test_invalid_requests_never_reach_the_database(client: TestClient) -> None:
    with (
        patch("app.api.routes.forecasts.create_session", side_effect=AssertionError),
        patch("app.forecast.service.create_session", side_effect=AssertionError),
    ):
        for params in ({"band": "11m"}, {"horizon_hours": 49}, {"mode": "F T"}):
            assert client.get("/api/v1/forecasts/bands", params=params).status_code == 422
        response = client.get("/api/v1/forecasts/stations", params={"callsign": "K1 ABC"})
        assert response.status_code == 422


def resolve(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in schema:
        schema = root["components"]["schemas"][schema["$ref"].rsplit("/", 1)[1]]
    return schema


def conforms(value: Any, schema: dict[str, Any], root: dict[str, Any], path: str) -> None:
    """Checks a value against an OpenAPI schema: types, required and extra keys."""

    schema = resolve(schema, root)
    if "anyOf" in schema:
        errors = []
        for option in schema["anyOf"]:
            try:
                conforms(value, option, root, path)
                return
            except AssertionError as error:
                errors.append(str(error))
        raise AssertionError(f"{path}: matches no option: {errors}")
    kind = schema.get("type")
    if "enum" in schema or "const" in schema:
        assert value in schema.get("enum", [schema.get("const")]), path
    if kind == "null":
        assert value is None, path
    elif kind == "string":
        assert isinstance(value, str), path
    elif kind == "boolean":
        assert isinstance(value, bool), path
    elif kind in ("number", "integer"):
        assert isinstance(value, int | float) and not isinstance(value, bool), path
        if "minimum" in schema:
            assert value >= schema["minimum"], path
        if "maximum" in schema:
            assert value <= schema["maximum"], path
    elif kind == "array":
        assert isinstance(value, list), path
        for n, item in enumerate(value):
            conforms(item, schema.get("items", {}), root, f"{path}[{n}]")
    elif kind == "object":
        assert isinstance(value, dict), path
        properties = schema.get("properties", {})
        missing = set(schema.get("required", [])) - set(value)
        assert not missing, f"{path}: missing {missing}"
        if schema.get("additionalProperties") is False or properties:
            extra = set(value) - set(properties)
            assert not extra, f"{path}: unexpected {extra}"
        for key, item in value.items():
            if key in properties:
                conforms(item, properties[key], root, f"{path}.{key}")


def test_responses_conform_to_the_published_schema(client: TestClient) -> None:
    root = client.get("/openapi.json").json()
    paths = root["paths"]
    requests: list[tuple[str, dict[str, Any]]] = [
        ("/api/v1/forecasts/bands", {}),
        ("/api/v1/forecasts/bands", {"band": ["10m", "160m"], "model": "persistence"}),
        ("/api/v1/forecasts/stations", {"callsign": "K1ABC"}),
        ("/api/v1/forecasts/stations", {"callsign": "N0BODY"}),
    ]
    for path, params in requests:
        response = client.get(path, params=params)
        schema = paths[path]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        conforms(response.json(), schema, root, path)

    error = client.get("/api/v1/forecasts/bands", params={"horizon_hours": 72})
    example = paths["/api/v1/forecasts/bands"]["get"]["responses"]["422"]["content"][
        "application/json"
    ]["examples"]["unsupported_horizon"]["value"]
    assert set(error.json()["error"]) == set(example["error"])


def test_the_conformance_check_catches_a_mismatch(client: TestClient) -> None:
    root = client.get("/openapi.json").json()
    schema = {"$ref": "#/components/schemas/ForecastsResponse"}

    with pytest.raises(AssertionError, match="unexpected"):
        conforms({"forecasts": [], "unavailable": [], "extra": 1}, schema, root, "x")
    with pytest.raises(AssertionError, match="missing"):
        conforms({"forecasts": []}, schema, root, "x")
