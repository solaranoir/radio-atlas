"""The forecast API (Phase 4 Story 6.1), on the real service with a fake history."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.api.routes.forecasts import ForecastsResponse, select_bands
from app.forecast.base import ForecastUnavailableError
from app.forecast.cache import ForecastCache
from app.forecast.inputs import ForecastInputs
from app.forecast.models import BandTarget, ForecastContractError, StationTarget
from app.forecast.outcomes import HourlyActivity
from app.forecast.persistence import PersistenceModel
from app.forecast.service import ForecastService, default_models, get_forecast_cache
from app.main import create_app

HOUR = timedelta(hours=1)
NOW = datetime(2026, 12, 6, 10, 20, tzinfo=UTC)
ACTIVE = [("10m", "CW"), ("10m", "FT8"), ("15m", "FT8")]


def history(
    target: BandTarget | StationTarget, start: datetime, through: datetime
) -> ForecastInputs:
    """10m and 15m open 12:00-17:00 UTC; K1ABC heard in the evening; others never."""

    hours = [start + n * HOUR for n in range(int((through - start) / HOUR))]
    rows = []
    if isinstance(target, BandTarget) and (target.band, target.mode) in ACTIVE:
        rows = [HourlyActivity(h, 4000 if 12 <= h.hour < 18 else 100, 50) for h in hours]
    elif isinstance(target, StationTarget) and target.callsign == "K1ABC":
        rows = [HourlyActivity(h, 12, 4) for h in hours if 18 <= h.hour < 22]
    return ForecastInputs(target, start, through, activity=rows, collected=frozenset(hours))


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def client(clock: Clock) -> Iterator[TestClient]:
    cache = ForecastCache(
        ForecastService(default_models(), default="seasonal_baseline", load=history, now=clock),
        now=clock,
    )
    app = create_app()
    app.dependency_overrides[get_forecast_cache] = lambda: cache
    with patch("app.api.routes.forecasts._active", return_value=ACTIVE):
        yield TestClient(app)


def bands(client: TestClient, **params: Any) -> Any:
    return client.get("/api/v1/forecasts/bands", params=params)


def test_every_active_band_by_default(client: TestClient) -> None:
    response = bands(client)

    assert response.status_code == 200
    body = response.json()
    assert [f["target"]["label"] for f in body["forecasts"]] == ["10m CW", "10m FT8", "15m FT8"]
    assert body["unavailable"] == []
    forecast = body["forecasts"][1]
    assert forecast["model"]["name"] == "seasonal_baseline"
    assert forecast["opening_definition"] == "opening-v2"
    assert forecast["opening_threshold"] == 1000
    assert forecast["opening_description"] == (
        "10m FT8 is open in an hour with at least 1,000 reports (25% of its typical daily peak)"
    )
    assert len(forecast["hours"]) == 24
    assert forecast["hours"][0]["start"] == "2026-12-06T11:00:00Z"
    by_hour = {h["start"][11:13]: h for h in forecast["hours"]}
    assert by_hour["14"]["opening_probability"] > 0.9
    assert by_hour["03"]["opening_probability"] < 0.1
    assert by_hour["14"]["confidence"]["level"] == "high"
    assert by_hour["14"]["activity"]["expected"] == 4000


def test_band_and_mode_scoping(client: TestClient) -> None:
    by_band = bands(client, band="10m").json()
    by_mode = bands(client, mode="ft8").json()
    both = bands(client, band=["10m", "15m"], mode="FT8").json()

    assert [f["target"]["label"] for f in by_band["forecasts"]] == ["10m CW", "10m FT8"]
    assert [f["target"]["label"] for f in by_mode["forecasts"]] == ["10m FT8", "15m FT8"]
    assert [f["target"]["label"] for f in both["forecasts"]] == ["10m FT8", "15m FT8"]


def test_bands_without_history_are_listed_as_unavailable(client: TestClient) -> None:
    body = bands(client, band="160m", mode="CW").json()

    assert body["forecasts"] == []
    assert body["unavailable"] == [
        {
            "target": {
                "kind": "band",
                "label": "160m CW",
                "band": "160m",
                "mode": "CW",
                "callsign": None,
                "direction": None,
            },
            "reason": "no_history",
            "message": "No reports for 160m CW in the 30 days before the forecast",
        }
    ]


def test_the_horizon_and_model_can_be_chosen(client: TestClient) -> None:
    body = bands(client, band="15m", horizon_hours=6, model="persistence").json()

    forecast = body["forecasts"][0]
    assert len(forecast["hours"]) == 6
    assert forecast["model"] == {"name": "persistence", "version": "persistence-v2"}


def test_station_forecasts(client: TestClient) -> None:
    response = client.get("/api/v1/forecasts/stations", params={"callsign": "k1abc"})

    forecast = response.json()["forecasts"][0]
    assert forecast["target"]["label"] == "K1ABC (sender)"
    assert forecast["opening_threshold"] is None
    assert forecast["opening_description"] == (
        "K1ABC is active in an hour when it is heard at least once"
    )
    by_hour = {h["start"][11:13]: h["opening_probability"] for h in forecast["hours"]}
    assert by_hour["19"] > 0.9 and by_hour["03"] < 0.1


def test_stations_never_heard_are_unavailable(client: TestClient) -> None:
    body = client.get(
        "/api/v1/forecasts/stations", params={"callsign": "N0BODY", "direction": "receiver"}
    ).json()

    assert body["forecasts"] == []
    assert body["unavailable"][0]["reason"] == "no_history"
    assert body["unavailable"][0]["target"]["label"] == "N0BODY (receiver)"


def test_forecasts_are_cached_until_the_next_rollup(client: TestClient, clock: Clock) -> None:
    first = bands(client, band="15m")
    second = bands(client, band="15m")
    clock.now = NOW + HOUR  # The 11:00 rollup is in.
    third = bands(client, band="15m")

    issued = [r.json()["forecasts"][0]["issued_at"] for r in (first, second, third)]
    assert issued[0] == issued[1] == "2026-12-06T10:20:00Z"
    assert issued[2] == "2026-12-06T11:20:00Z"
    # 10:20 to the 11:15 rollup.
    assert first.headers["Cache-Control"] == "public, max-age=3300"


@pytest.mark.parametrize("horizon", [0, -3, 49, 72])
def test_unsupported_horizons_say_so(client: TestClient, horizon: int) -> None:
    for response in (
        bands(client, horizon_hours=horizon),
        client.get(
            "/api/v1/forecasts/stations", params={"callsign": "K1ABC", "horizon_hours": horizon}
        ),
    ):
        assert response.status_code == 422
        assert response.json()["error"] == {
            "code": "unsupported_horizon",
            "message": f"horizon_hours must be between 1 and 48; got {horizon}",
        }


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"horizon_hours": "x"}, "horizon_hours"),
        ({"model": "voacap"}, "model"),
        ({"band": "11m"}, "band"),
        ({"band": "20"}, "band"),
        ({"band": ["10m"] * 21}, "band"),
        ({"mode": "FT 8"}, "mode"),
        ({"mode": "<script>"}, "mode"),
        ({"mode": "A" * 17}, "mode"),
    ],
)
def test_malformed_band_parameters_are_rejected(
    client: TestClient, params: dict[str, Any], field: str
) -> None:
    response = bands(client, **params)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["details"][0]["loc"] == ["query", field]


@pytest.mark.parametrize("callsign", ["", "K1 ABC", "/K1ABC", "K1ABC//P", "A" * 33, "K1ABC;DROP"])
def test_malformed_callsigns_are_rejected(client: TestClient, callsign: str) -> None:
    response = client.get("/api/v1/forecasts/stations", params={"callsign": callsign})

    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["loc"] == ["query", "callsign"]


def test_portable_callsigns_and_band_case_are_accepted(client: TestClient) -> None:
    station = client.get("/api/v1/forecasts/stations", params={"callsign": " k1abc/p "})
    band = bands(client, band=" 15M ", mode="ft8")

    assert station.status_code == 200
    assert station.json()["unavailable"][0]["target"]["callsign"] == "K1ABC/P"
    assert [f["target"]["label"] for f in band.json()["forecasts"]] == ["15m FT8"]


def test_a_model_that_cant_reach_the_horizon_is_a_request_error(clock: Clock) -> None:
    class Short(PersistenceModel):
        max_horizon_hours = 12

    short = Short()
    cache = ForecastCache(
        ForecastService({"persistence": short}, default="persistence", load=history, now=clock),
        now=clock,
    )
    app = create_app()
    app.dependency_overrides[get_forecast_cache] = lambda: cache

    with patch("app.api.routes.forecasts._active", return_value=ACTIVE):
        response = TestClient(app).get("/api/v1/forecasts/bands", params={"horizon_hours": 24})

    assert response.status_code == 422
    assert response.json()["error"] == {
        "code": "unsupported_horizon",
        "message": "persistence forecasts at most 12 hours ahead",
    }


def test_a_broken_forecast_is_reported_not_served(client: TestClient) -> None:
    with patch.object(
        ForecastService, "forecast", side_effect=ForecastContractError(["hours out of order"])
    ):
        response = bands(client, band="15m")

    assert response.status_code == 200
    assert response.json()["forecasts"] == []
    assert response.json()["unavailable"][0]["reason"] == "forecast_failed"
    assert "consistency checks" in response.json()["unavailable"][0]["message"]


def test_every_response_matches_its_schema(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    fields = schema["components"]["schemas"]["ForecastsResponse"]["properties"]
    assert set(fields) == {"forecasts", "unavailable"}

    for response in (
        bands(client),
        bands(client, band="160m"),
        client.get("/api/v1/forecasts/stations", params={"callsign": "K1ABC"}),
    ):
        ForecastsResponse.model_validate(response.json())


def test_a_callsign_is_required(client: TestClient) -> None:
    assert client.get("/api/v1/forecasts/stations").status_code == 422


def test_select_bands() -> None:
    def labels(bands: list[str], modes: list[str]) -> list[str]:
        return [t.label() for t in select_bands(ACTIVE, bands, modes)]

    assert labels([], []) == ["10m CW", "10m FT8", "15m FT8"]
    assert labels(["10M"], []) == ["10m CW", "10m FT8"]
    assert labels(["10m"], ["RTTY"]) == ["10m RTTY"]
    assert labels(["6m"], []) == ["6m CW", "6m FT8"]
    assert labels([], ["FT4"]) == []


# The cache on its own.


class Counting:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(
        self, target: BandTarget | StationTarget, start: datetime, through: datetime
    ) -> ForecastInputs:
        self.calls += 1
        return history(target, start, through)


def counted(clock: Clock, **kwargs: Any) -> tuple[ForecastCache, Counting]:
    load = Counting()
    service = ForecastService(default_models(), default="seasonal_baseline", load=load, now=clock)
    return ForecastCache(service, now=clock, **kwargs), load


async def test_concurrent_requests_share_one_computation(clock: Clock) -> None:
    cache, load = counted(clock)
    ten = BandTarget(band="10m", mode="FT8")

    results = await asyncio.gather(*(cache.forecast(ten, horizon_hours=6) for _ in range(5)))

    assert load.calls == 1
    assert len({id(r) for r in results}) == 1
    assert cache._inflight == {}


async def test_refusals_are_cached_too(clock: Clock) -> None:
    cache, load = counted(clock)
    nobody = StationTarget(callsign="N0BODY", direction="sender")

    for _ in range(2):
        with pytest.raises(ForecastUnavailableError):
            await cache.forecast(nobody, horizon_hours=6)

    assert load.calls == 1


async def test_horizons_and_models_are_cached_separately(clock: Clock) -> None:
    cache, load = counted(clock)
    ten = BandTarget(band="10m", mode="FT8")

    await cache.forecast(ten, horizon_hours=6)
    await cache.forecast(ten, horizon_hours=12)
    await cache.forecast(ten, horizon_hours=6, model="persistence")
    await cache.forecast(ten, horizon_hours=6, model="seasonal_baseline")

    assert load.calls == 3


async def test_old_and_excess_entries_are_dropped(clock: Clock) -> None:
    cache, _ = counted(clock, max_entries=2)
    targets = [BandTarget(band="10m", mode=m) for m in ("CW", "FT8")] + [
        BandTarget(band="15m", mode="FT8")
    ]

    for target in targets:
        await cache.forecast(target, horizon_hours=1)
    assert len(cache) == 2
    clock.now = NOW + HOUR
    await cache.forecast(targets[0], horizon_hours=1)

    assert len(cache) == 1
    assert cache.fresh_until() == NOW.replace(hour=12, minute=15)
