"""The baseline statistical forecaster (Story 5.2)."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from app.config import Settings
from app.forecast.baseline import BaselineConfig, SeasonalBaselineModel, weighted_quantile
from app.forecast.confidence import effective_samples
from app.forecast.inputs import ForecastInputs, SolarReading
from app.forecast.models import BandTarget, Forecast, ForecastHour, ForecastRequest
from app.forecast.outcomes import HourlyActivity
from app.forecast.service import data_through, default_models

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
AS_OF = datetime(2026, 12, 6, 10, 20, tzinfo=UTC)
THROUGH = data_through(AS_OF)  # 10:00
TEN = BandTarget(band="10m", mode="FT8")
MODEL = SeasonalBaselineModel()

# Activity for a past hour: (reports, senders), or None for no reports.
Pattern = Callable[[datetime], tuple[int, int] | None]


def inputs(
    pattern: Pattern,
    *,
    solar: list[SolarReading] | None = None,
    outages: set[datetime] | None = None,
) -> ForecastInputs:
    start = THROUGH - MODEL.history
    rows = []
    collected = set()
    hour = start
    while hour < THROUGH:
        if hour not in (outages or set()):
            collected.add(hour)
            value = pattern(hour)
            if value is not None:
                rows.append(HourlyActivity(hour, *value))
        hour += HOUR
    return ForecastInputs(
        target=TEN,
        history_start=start,
        data_through=THROUGH,
        activity=rows,
        solar=solar or [],
        ingestion_start=start,
        collected=frozenset(collected),
    )


async def run(
    pattern: Pattern, horizon: int = 24, *, model: SeasonalBaselineModel = MODEL, **kwargs: object
) -> Forecast:
    request = ForecastRequest(target=TEN, as_of=AS_OF, horizon_hours=horizon)
    return await model.forecast(request, inputs(pattern, **kwargs))  # type: ignore[arg-type]


def at(forecast: Forecast, hour: int) -> ForecastHour:
    return next(h for h in forecast.hours if h.start.hour == hour)


def daytime(hour: datetime) -> tuple[int, int] | None:
    """10m opens 12:00-17:00 UTC with 200 reports from 20 senders; otherwise 2 reports."""

    return (200, 20) if 12 <= hour.hour < 18 else (2, 1)


async def test_the_diurnal_pattern() -> None:
    forecast = await run(daytime)

    noon, night = at(forecast, 14), at(forecast, 3)
    assert noon.opening_probability > 0.95
    assert night.opening_probability < 0.05
    assert noon.activity is not None and noon.activity.expected == 200
    assert night.activity is not None and night.activity.expected == 2
    assert noon.confidence.level == "high"
    assert noon.confidence.history_hours == 28
    assert forecast.model.name == "seasonal_baseline"


async def test_probabilities_are_never_certain() -> None:
    forecast = await run(lambda hour: (200, 20))

    assert all(0.9 < h.opening_probability < 1 for h in forecast.hours)


async def test_recent_days_count_more() -> None:
    """Open on each of the last 7 days, closed for the 21 before: the season is changing."""

    def changing(hour: datetime) -> tuple[int, int] | None:
        return (200, 20) if THROUGH - hour <= 7 * DAY else None

    forecast = await run(changing, horizon=1)

    weights = [0.5 ** (k / 7) for k in range(1, 29)]
    expected = (sum(weights[:7]) + 0.5) / (sum(weights) + 1)
    probability = forecast.hours[0].opening_probability
    assert probability == pytest.approx(expected)
    assert probability > 0.4 > 7 / 28  # A plain average would say 25%.


async def test_the_range_spreads_with_the_history() -> None:
    forecast = await run(lambda hour: (10 * (hour.day % 10 + 1), 5), horizon=1)

    activity = forecast.hours[0].activity
    # 28 days: the 2nd smallest to 2nd largest covers 25/29 of outcomes.
    assert activity is not None and activity.coverage == pytest.approx(25 / 29)
    assert activity.lower < activity.expected < activity.upper
    assert activity.lower >= 10 and activity.upper <= 100


async def test_outages_are_skipped_not_counted_as_closed() -> None:
    # Ingestion was down for the 14:00 hour on 10 of the 28 days.
    outages = {datetime(2026, 12, 6, 14, tzinfo=UTC) - k * DAY for k in range(1, 11)}

    forecast = await run(daytime, outages=outages)

    noon = at(forecast, 14)
    # The 18 days left were all open. Counted as closed, the outages would
    # have given about 0.3; skipped, only the prior holds it below 0.9.
    assert noon.opening_probability > 0.85
    assert noon.confidence.history_hours == 18
    assert noon.confidence.coverage == pytest.approx(18 / 28)
    assert noon.confidence.reasons[0] == "Based on 18 of the last 28 days of this hour."
    full = at(await run(daytime), 14)
    assert noon.confidence.score < full.confidence.score


async def test_too_little_history_gives_no_range() -> None:
    # Only the last 4 days were collected (enough to set the opening threshold).
    outages = {THROUGH - MODEL.history + n * HOUR for n in range(26 * 24)}
    strict = SeasonalBaselineModel(BaselineConfig(min_samples=5))

    forecast = await run(daytime, outages=outages, model=strict)

    # Tomorrow 10:00 has four comparable hours, one fewer than this model needs.
    last = forecast.hours[-1]
    assert last.activity is None and last.confidence.level == "low"
    assert "Only 4 comparable past hour(s); at least 5" in last.confidence.reasons[0]


def stormy(hour: datetime) -> bool:
    """Kp was 6.33 on the days 3, 10 and 17 days back."""

    return (THROUGH - hour).days in (2, 9, 16)


def kp_history(now: float | None) -> list[SolarReading]:
    readings = []
    hour = THROUGH - MODEL.history
    while hour < THROUGH:
        if hour.hour % 3 == 0:
            readings.append(SolarReading(hour, "kp_index", 6.33 if stormy(hour) else 1.67))
        hour += HOUR
    if now is not None:
        readings.append(SolarReading(THROUGH - HOUR, "kp_index", now))
    return readings


def storms_close_ten(hour: datetime) -> tuple[int, int] | None:
    return None if stormy(hour) else daytime(hour)


async def test_a_disturbed_field_favours_past_disturbed_hours() -> None:
    quiet = await run(storms_close_ten, solar=kp_history(now=1.67))
    disturbed = await run(storms_close_ten, solar=kp_history(now=6.33))

    near_quiet, near_disturbed = at(quiet, 14), at(disturbed, 14)
    assert near_disturbed.opening_probability < near_quiet.opening_probability - 0.15
    assert any("Kp is 6.33" in note for note in disturbed.method_notes)
    # Beyond 12 hours ahead the disturbance isn't assumed to last.
    tomorrow = [h for h in disturbed.hours if h.start - THROUGH >= 12 * HOUR]
    same = [h for h in quiet.hours if h.start - THROUGH >= 12 * HOUR]
    assert [h.opening_probability for h in tomorrow] == [h.opening_probability for h in same]


async def test_no_disturbed_history_means_no_adjustment_and_says_so() -> None:
    calm = [r for r in kp_history(now=None) if r.value < 5]
    calm.append(SolarReading(THROUGH - HOUR, "kp_index", 7.0))

    forecast = await run(daytime, solar=calm)

    assert any("no disturbed hours" in note for note in forecast.method_notes)
    assert "the history has no hour like it" in forecast.hours[0].confidence.reasons[0]
    assert at(forecast, 14).opening_probability > 0.95


async def test_no_kp_reading_is_noted() -> None:
    forecast = await run(daytime)

    assert "No recent Kp reading, so no solar adjustment." in forecast.method_notes


def test_versions_follow_the_parameters() -> None:
    default = SeasonalBaselineModel()
    tuned = SeasonalBaselineModel(BaselineConfig(half_life_days=14))

    assert default.version.startswith("seasonal-baseline-v3.")
    assert default.version == SeasonalBaselineModel().version
    assert tuned.version != default.version
    assert default.info.version == default.version


def test_weighted_statistics() -> None:
    assert weighted_quantile([5, 1, 3], [1, 1, 1], 0.5) == 3
    assert weighted_quantile([1, 100], [9, 1], 0.5) == 1
    assert weighted_quantile([1, 100], [1, 9], 0.5) == 100
    assert weighted_quantile([1, 2, 3, 4], [1, 1, 1, 1], 0.1) == 1
    assert weighted_quantile([1, 2, 3, 4], [1, 1, 1, 1], 0.9) == 4
    assert effective_samples([1, 1, 1, 1]) == 4
    assert effective_samples([1, 0, 0]) == 1
    assert effective_samples([]) == 0


def test_the_baseline_is_the_default_model() -> None:
    settings = Settings(radio_atlas_database_url="postgresql://unused/db")

    assert settings.radio_atlas_forecast_model == "seasonal_baseline"
    assert sorted(default_models()) == ["persistence", "seasonal_baseline"]
    with pytest.raises(ValueError, match="seasonal_baseline"):
        Settings(radio_atlas_database_url="postgresql://unused/db", radio_atlas_forecast_model="ml")
