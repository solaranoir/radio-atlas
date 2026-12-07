"""The forecast contract (Story 5.1)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from app.forecast.inputs import ForecastInputs, SolarReading
from app.forecast.models import (
    MAX_HORIZON_HOURS,
    ActivityInterval,
    BandTarget,
    ConfidenceLevel,
    Forecast,
    ForecastConfidence,
    ForecastHour,
    ForecastRequest,
    StationTarget,
    ceil_hour,
    check_forecast,
    floor_hour,
)
from app.forecast.outcomes import (
    OPENING_DEFINITION,
    HourlyActivity,
    describe_opening,
    is_open,
    opening_threshold,
)

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
NOW = datetime(2026, 12, 6, 10, 20, tzinfo=UTC)
BAND = BandTarget(band="10m", mode="FT8")


def confidence(level: ConfidenceLevel = "medium") -> ForecastConfidence:
    return ForecastConfidence(level=level, score=0.5, history_hours=28)


def hour(start: datetime, **overrides: Any) -> ForecastHour:
    data: dict[str, Any] = {
        "start": start,
        "opening_probability": 0.7,
        "activity": ActivityInterval(expected=40, lower=10, upper=90, coverage=0.8),
        "confidence": confidence(),
    }
    data.update(overrides)
    return ForecastHour(**data)


def request(**overrides: Any) -> ForecastRequest:
    data: dict[str, Any] = {"target": BAND, "as_of": NOW, "horizon_hours": 3}
    data.update(overrides)
    return ForecastRequest(**data)


def forecast_for(req: ForecastRequest, **overrides: Any) -> Forecast:
    data: dict[str, Any] = {
        "target": req.target,
        "issued_at": req.as_of,
        "data_through": floor_hour(req.as_of),
        "model": {"name": "test_model", "version": "test-v1"},
        "opening_definition": OPENING_DEFINITION,
        "hours": tuple(hour(start) for start in req.hours()),
        "expires_at": req.start + HOUR,
    }
    data.update(overrides)
    return Forecast(**data)


def test_a_request_covers_whole_hours_from_the_next_one() -> None:
    req = request()

    assert req.start == datetime(2026, 12, 6, 11, tzinfo=UTC)
    assert req.hours() == [req.start, req.start + HOUR, req.start + 2 * HOUR]
    assert req.end == req.start + 3 * HOUR
    # On the hour, the hour itself is next.
    assert request(as_of=datetime(2026, 12, 6, 11, tzinfo=UTC)).start == req.start


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"horizon_hours": 0}, "greater than or equal to 1"),
        ({"horizon_hours": MAX_HORIZON_HOURS + 1}, "less than or equal to 48"),
        ({"as_of": datetime(2026, 12, 6, 10)}, "timezone-aware"),
        ({"target": {"kind": "band", "band": "10m"}}, "mode"),
        ({"target": {"kind": "grid", "square": "FN31"}}, "does not match any of the expected"),
    ],
)
def test_invalid_requests(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        request(**overrides)


def test_targets() -> None:
    station = StationTarget(callsign="g4xyz", direction="sender")

    assert station.callsign == "G4XYZ"
    assert station.label() == "G4XYZ (sender)"
    assert BAND.label() == "10m FT8"
    parsed = ForecastRequest.model_validate(
        {
            "target": {"kind": "station", "callsign": "K1ABC", "direction": "receiver"},
            "as_of": NOW,
            "horizon_hours": 1,
        }
    )
    assert isinstance(parsed.target, StationTarget)


def test_hour_helpers() -> None:
    assert floor_hour(NOW) == datetime(2026, 12, 6, 10, tzinfo=UTC)
    assert ceil_hour(NOW) == datetime(2026, 12, 6, 11, tzinfo=UTC)
    on_the_hour = datetime(2026, 12, 6, 10, tzinfo=UTC)
    assert ceil_hour(on_the_hour) == floor_hour(on_the_hour) == on_the_hour


@pytest.mark.parametrize(
    ("interval", "message"),
    [
        ({"expected": 5, "lower": 10, "upper": 90}, "lower <= expected <= upper"),
        ({"expected": 95, "lower": 10, "upper": 90}, "lower <= expected <= upper"),
        ({"expected": -1, "lower": 0, "upper": 1}, "greater than or equal to 0"),
        ({"expected": 5, "lower": 0, "upper": float("inf")}, "finite"),
        ({"expected": 5, "lower": 0, "upper": 9, "coverage": 1.0}, "less than 1"),
    ],
)
def test_intervals_must_make_sense(interval: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        ActivityInterval(**{"coverage": 0.8, **interval})


def test_hours() -> None:
    start = datetime(2026, 12, 6, 11, tzinfo=UTC)

    assert hour(start).end == start + HOUR
    with pytest.raises(ValidationError, match="on the hour"):
        hour(start + timedelta(minutes=30))
    with pytest.raises(ValidationError, match="less than or equal to 1"):
        hour(start, opening_probability=1.2)
    # Without an activity interval, confidence can only be low.
    with pytest.raises(ValidationError, match="must have low confidence"):
        hour(start, activity=None)
    assert hour(start, activity=None, confidence=confidence("low")).activity is None


def test_a_valid_forecast_answers_its_request() -> None:
    req = request()

    assert check_forecast(req, forecast_for(req)) == []


def test_forecast_shape_rules() -> None:
    req = request()
    starts = req.hours()

    with pytest.raises(ValidationError, match="consecutive"):
        forecast_for(req, hours=(hour(starts[0]), hour(starts[2])))
    with pytest.raises(ValidationError, match="after it was issued"):
        forecast_for(req, data_through=NOW + HOUR)
    with pytest.raises(ValidationError, match="in the past"):
        forecast_for(req, hours=(hour(starts[0] - 3 * HOUR),))
    with pytest.raises(ValidationError, match="at least 1 item"):
        forecast_for(req, hours=())


def test_check_forecast_lists_every_mismatch() -> None:
    req = request()
    other = request(target=StationTarget(callsign="K1ABC", direction="sender"), horizon_hours=2)

    problems = check_forecast(
        req, forecast_for(other, issued_at=NOW - HOUR, data_through=NOW - HOUR)
    )

    assert problems == [
        "the forecast is for a different target",
        "the forecast must cover 3 hour(s) from 2026-12-06T11:00:00+00:00",
        "issued_at must be the request's as_of",
    ]


def test_forecasts_round_trip_through_json() -> None:
    forecast = forecast_for(request())

    assert Forecast.model_validate_json(forecast.model_dump_json()) == forecast


# The opening definition


def day_of(peak: int, *, day: datetime) -> list[HourlyActivity]:
    """A day with a quiet floor and one peak hour."""

    return [HourlyActivity(day + h * HOUR, peak if h == 14 else 5, 3) for h in range(24)]


def threshold_for(rows: list[HourlyActivity], missing: set[datetime] | None = None) -> float | None:
    """Only the days with rows were collected, less ``missing`` hours."""

    gone = missing or set()
    days = {row.start.date() for row in rows}
    return opening_threshold(rows, lambda hour: hour.date() in days and hour not in gone, END)


END = datetime(2026, 12, 6, 10, tzinfo=UTC)
TODAY = datetime(2026, 12, 6, tzinfo=UTC)


def test_the_threshold_is_a_quarter_of_the_median_daily_peak() -> None:
    rows = [
        r for n, peak in enumerate((400, 800, 1200), 1) for r in day_of(peak, day=TODAY - n * DAY)
    ]

    assert threshold_for(rows) == 0.25 * 800


def test_today_and_days_beyond_28_dont_count() -> None:
    rows = day_of(800, day=TODAY - DAY) + day_of(800, day=TODAY - 2 * DAY)
    rows += day_of(800, day=TODAY - 3 * DAY)
    rows += day_of(99_999, day=TODAY)  # Not complete yet.
    rows += day_of(99_999, day=TODAY - 29 * DAY)  # Too old.

    assert threshold_for(rows) == 200


def test_days_missing_hours_dont_count_and_too_few_days_give_no_threshold() -> None:
    rows = [r for n in (1, 2, 3) for r in day_of(800, day=TODAY - n * DAY)]
    # Day 3 lost 7 hours to an outage: its peak might have been missed.
    outage = {TODAY - 3 * DAY + h * HOUR for h in range(15, 22)}

    assert threshold_for(rows, outage) is None
    # A day with 6 missing hours still counts.
    assert threshold_for(rows, set(list(outage)[:6])) == 200


def test_collected_days_with_no_reports_have_a_peak_of_zero() -> None:
    rows = [r for n in (1, 2) for r in day_of(800, day=TODAY - n * DAY)]
    quiet = {TODAY - n * DAY + h * HOUR for n in (3, 4, 5) for h in range(24)}

    # Three silent but collected days pull the median peak to zero.
    found = opening_threshold(
        rows, lambda hour: hour.date() in {r.start.date() for r in rows} or hour in quiet, END
    )
    assert found == 0


@pytest.mark.parametrize(
    ("reports", "open_"), [(200, True), (5000, True), (199, False), (0, False)]
)
def test_a_band_is_open_at_its_threshold(reports: int, open_: bool) -> None:
    assert is_open(BAND, HourlyActivity(NOW, reports, 1), 200.0) is open_


def test_no_rows_never_open_a_band_even_at_a_zero_threshold() -> None:
    assert not is_open(BAND, None, 0.0)
    assert is_open(BAND, HourlyActivity(NOW, 1, 1), 0.0)
    with pytest.raises(ValueError, match="needs its threshold"):
        is_open(BAND, HourlyActivity(NOW, 1, 1))


def test_one_report_makes_a_station_active() -> None:
    station = StationTarget(callsign="K1ABC", direction="sender")

    assert not is_open(station, None)
    assert is_open(station, HourlyActivity(NOW, 1, 1))


def test_the_definition_is_described_in_words() -> None:
    assert OPENING_DEFINITION == "opening-v2"
    assert describe_opening(BAND, 30_559.5) == (
        "10m FT8 is open in an hour with at least 30,560 reports (25% of its typical daily peak)"
    )
    assert (
        describe_opening(BAND)
        == "10m FT8 is open in an hour with at least 25% of its typical daily peak"
    )
    assert "K1ABC is active" in describe_opening(
        StationTarget(callsign="K1ABC", direction="sender")
    )


# Inputs


def test_inputs_index_hours_and_know_what_was_collected() -> None:
    start = datetime(2026, 12, 3, tzinfo=UTC)
    through = datetime(2026, 12, 6, 9, tzinfo=UTC)
    row = HourlyActivity(start + 30 * HOUR, 40, 6)
    inputs = ForecastInputs(
        target=BAND,
        history_start=start,
        data_through=through,
        activity=[row],
        ingestion_start=start + 24 * HOUR,
    )

    assert inputs.at(row.start) == row
    assert inputs.at(row.start + HOUR) is None
    assert inputs.known(row.start + HOUR)  # Collected, no reports.
    assert not inputs.known(start + HOUR)  # Before collection began.
    assert not inputs.known(through)  # Not yet complete.


def test_inputs_refuse_data_from_outside_the_window() -> None:
    start = datetime(2026, 12, 3, tzinfo=UTC)
    through = datetime(2026, 12, 6, 9, tzinfo=UTC)

    with pytest.raises(ValueError, match="outside the history window"):
        ForecastInputs(BAND, start, through, activity=[HourlyActivity(through, 1, 1)])


def test_inputs_skip_outage_hours_and_find_recent_solar_readings() -> None:
    start = datetime(2026, 12, 3, tzinfo=UTC)
    through = datetime(2026, 12, 6, 9, tzinfo=UTC)
    readings = [
        SolarReading(through - 5 * HOUR, "kp_index", 3.0),
        SolarReading(through - 2 * HOUR, "kp_index", 5.33),
        SolarReading(through - HOUR, "solar_flux", 150.0),
    ]
    inputs = ForecastInputs(
        BAND,
        start,
        through,
        solar=readings,
        collected=frozenset({through - HOUR}),
    )

    assert inputs.known(through - HOUR) and not inputs.known(through - 2 * HOUR)
    assert inputs.latest_solar("kp_index", through, timedelta(hours=3)) == readings[1]
    assert inputs.latest_solar("kp_index", through - 3 * HOUR, timedelta(hours=1)) is None
    assert inputs.latest_solar("kp_index", through - 3 * HOUR, timedelta(hours=3)) == readings[0]
