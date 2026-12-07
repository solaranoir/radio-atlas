"""The persistence reference model and the forecast service (Story 5.1)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.forecast.base import ForecastModel, ForecastUnavailableError
from app.forecast.inputs import ForecastInputs
from app.forecast.models import (
    BandTarget,
    Forecast,
    ForecastContractError,
    ForecastRequest,
    StationTarget,
)
from app.forecast.outcomes import OPENING_HISTORY, HourlyActivity
from app.forecast.persistence import PersistenceModel
from app.forecast.service import ForecastService, data_through

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
NOW = datetime(2026, 12, 6, 10, 20, tzinfo=UTC)
BAND = BandTarget(band="10m", mode="FT8")


class History:
    """A loader serving fixed rows, recording what was asked for."""

    def __init__(
        self,
        *rows: HourlyActivity,
        missing: set[datetime] | None = None,
        heard: bool = True,
    ) -> None:
        self.rows = rows
        # Unless the target was never heard, each day peaks at 400 reports at
        # 06:00 UTC, so a band is open from 100 reports an hour.
        self.heard = heard
        self.missing = missing or set()
        self.calls: list[tuple[datetime, datetime]] = []

    def __call__(
        self, target: BandTarget | StationTarget, start: datetime, through: datetime
    ) -> ForecastInputs:
        self.calls.append((start, through))
        hours = [start + n * HOUR for n in range(int((through - start) / HOUR))]
        peaks = [HourlyActivity(h, 400, 30) for h in hours if h.hour == 6] if self.heard else []
        return ForecastInputs(
            target=target,
            history_start=start,
            data_through=through,
            activity=[row for row in (*self.rows, *peaks) if start <= row.start < through],
            collected=frozenset(h for h in hours if h not in self.missing),
        )


def service(history: History, *models: ForecastModel, **kwargs: Any) -> ForecastService:
    models = models or (PersistenceModel(),)
    return ForecastService(
        {model.name: model for model in models},
        default=models[0].name,
        load=history,
        now=lambda: NOW,
        **kwargs,
    )


def test_data_through_is_the_newest_complete_rollup_hour() -> None:
    at = datetime(2026, 12, 6, 10, tzinfo=UTC)
    assert data_through(at + timedelta(minutes=20)) == at
    assert data_through(at + timedelta(minutes=14)) == at - HOUR
    assert data_through(at + timedelta(minutes=15)) == at


async def test_persistence_repeats_the_latest_same_hour() -> None:
    # 11:00 yesterday was open; 12:00 yesterday was quiet; 13:00 had no reports.
    yesterday = datetime(2026, 12, 5, 11, tzinfo=UTC)
    history = History(HourlyActivity(yesterday, 120, 14), HourlyActivity(yesterday + HOUR, 4, 2))

    forecast = await service(history).forecast(BAND, horizon_hours=3)

    assert [h.start for h in forecast.hours] == [yesterday + DAY + n * HOUR for n in range(3)]
    assert [h.opening_probability for h in forecast.hours] == [1.0, 0.0, 0.0]
    # One past value is not a range.
    assert all(h.activity is None for h in forecast.hours)
    assert all(h.confidence.level == "low" for h in forecast.hours)
    assert forecast.model.version == "persistence-v2"
    assert forecast.opening_threshold == 100
    assert forecast.data_through == datetime(2026, 12, 6, 10, tzinfo=UTC)
    # The service loads the 29 days the opening threshold needs.
    assert history.calls == [(forecast.data_through - OPENING_HISTORY, forecast.data_through)]


async def test_persistence_looks_back_further_for_hours_not_yet_seen_yesterday() -> None:
    # 36 hours ahead: the same hour yesterday hasn't happened yet at as_of.
    two_days_ago = datetime(2026, 12, 5, 22, tzinfo=UTC)
    history = History(HourlyActivity(two_days_ago, 300, 5))

    forecast = await service(history).forecast(BAND, horizon_hours=36)

    last = forecast.hours[-1]
    assert last.start == two_days_ago + 2 * DAY
    assert last.opening_probability == 1.0


async def test_hours_not_collected_are_unknown_not_closed() -> None:
    history = History(missing={datetime(2026, 12, 5, 11, tzinfo=UTC)})

    forecast = await service(history).forecast(BAND, horizon_hours=2)

    unknown, known = forecast.hours
    assert (unknown.opening_probability, unknown.activity) == (0.5, None)
    assert unknown.confidence.reasons == ("No data for the same hour on a previous day.",)
    assert known.opening_probability == 0.0
    assert known.confidence.reasons == ("Repeats one past hour; no measure of uncertainty.",)


async def test_a_past_as_of_sees_only_what_was_known_then() -> None:
    history = History()
    then = datetime(2026, 11, 1, 6, 40, tzinfo=UTC)

    forecast = await service(history).forecast(BAND, horizon_hours=1, as_of=then)

    assert forecast.issued_at == then
    assert history.calls[0][1] == datetime(2026, 11, 1, 6, tzinfo=UTC)


class Broken(ForecastModel):
    """Returns whatever forecast it was built with, to test the service's checks."""

    name = "broken"
    version = "broken-v1"
    history = DAY

    def __init__(self, change: dict[str, Any]) -> None:
        self.change = change

    async def forecast(self, request: ForecastRequest, inputs: ForecastInputs) -> Forecast:
        good = await PersistenceModel().forecast(request, inputs)
        return good.model_copy(update={"model": self.info, **self.change})


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"hours": ()}, "must cover"),
        ({"target": StationTarget(callsign="K1ABC", direction="sender")}, "different target"),
        ({"data_through": datetime(2026, 12, 6, 10, 15, tzinfo=UTC)}, "weren't complete"),
        ({"model": {"name": "other", "version": "other-v9"}}, "names model"),
    ],
)
async def test_the_service_refuses_forecasts_that_break_the_contract(
    change: dict[str, Any], problem: str
) -> None:
    with pytest.raises(ForecastContractError, match=problem):
        await service(History(), Broken(change)).forecast(BAND, horizon_hours=2)


class BandsOnly(PersistenceModel):
    name = "bands_only"
    max_horizon_hours = 6

    def supports(self, target: BandTarget | StationTarget) -> bool:
        return isinstance(target, BandTarget)


async def test_requests_a_model_cant_answer() -> None:
    forecasts = service(History(), BandsOnly(), PersistenceModel())
    station = StationTarget(callsign="K1ABC", direction="sender")

    with pytest.raises(ForecastUnavailableError) as unsupported:
        await forecasts.forecast(station, horizon_hours=1)
    with pytest.raises(ForecastUnavailableError) as too_long:
        await forecasts.forecast(BAND, horizon_hours=7)
    with pytest.raises(ForecastUnavailableError) as unknown:
        await forecasts.forecast(BAND, horizon_hours=1, model="voacap")

    assert unsupported.value.reason == "unsupported_target"
    assert too_long.value.reason == "horizon_too_long"
    assert unknown.value.reason == "unknown_model"
    # Another model can still be chosen by name.
    chosen = await forecasts.forecast(station, horizon_hours=1, model="persistence")
    assert chosen.model.name == "persistence"


def test_models_are_registered_under_their_own_names() -> None:
    with pytest.raises(ValueError, match="registered as"):
        ForecastService({"other": PersistenceModel()}, default="other", load=History())
    with pytest.raises(ValueError, match="default model"):
        ForecastService({"persistence": PersistenceModel()}, default="x", load=History())
    assert service(History(), BandsOnly(), PersistenceModel()).models == [
        "bands_only",
        "persistence",
    ]


async def test_a_target_never_heard_is_refused_not_forecast_closed() -> None:
    with pytest.raises(ForecastUnavailableError) as refused:
        await service(History(heard=False)).forecast(
            BandTarget(band="160m", mode="CW"), horizon_hours=3
        )

    assert refused.value.reason == "no_history"
    assert str(refused.value) == "No reports for 160m CW in the 29 days before the forecast"


async def test_a_band_without_enough_complete_days_is_refused() -> None:
    # Ingestion has been running for two days only.
    started = datetime(2026, 12, 4, 10, tzinfo=UTC)
    gap = {started - n * HOUR for n in range(1, 30 * 24)}

    with pytest.raises(ForecastUnavailableError) as refused:
        await service(History(missing=gap)).forecast(BAND, horizon_hours=3)

    assert refused.value.reason == "no_history"
    assert "Not enough complete days yet to know 10m FT8's usual peak" in str(refused.value)
