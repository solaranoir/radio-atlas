"""Forecast confidence scoring (Story 5.3)."""

import random
from datetime import UTC, datetime, timedelta

import pytest

from app.forecast.confidence import (
    HIGH,
    MEDIUM,
    effective_samples,
    freshness_driver,
    history_driver,
    level_for,
    order_statistic_interval,
    score_confidence,
    solar_match_driver,
)
from app.forecast.inputs import ForecastInputs
from app.forecast.models import BandTarget, ConfidenceDriver

HOUR = timedelta(hours=1)
THROUGH = datetime(2026, 12, 6, 10, tzinfo=UTC)
TEN = BandTarget(band="10m", mode="FT8")


@pytest.mark.parametrize(
    ("n", "lower", "upper", "coverage"),
    [
        # Fewer than 9 values: the full range, and the coverage it really has.
        (2, 1, 2, 1 / 3),
        (5, 1, 5, 4 / 6),
        (8, 1, 8, 7 / 9),
        (9, 1, 9, 8 / 10),
        # More values: the narrowest range still reaching 80%.
        # 14 values: j = 2 would give 11/15, under 80%, so the full range.
        (14, 1, 14, 13 / 15),
        (19, 2, 18, 16 / 20),
        (28, 2, 27, 25 / 29),
        (99, 10, 90, 80 / 100),
    ],
)
def test_order_statistic_intervals(n: int, lower: float, upper: float, coverage: float) -> None:
    values = list(range(n, 0, -1))  # Unsorted on purpose.

    found_lower, found_upper, found_coverage = order_statistic_interval(
        [float(v) for v in values], 0.8
    )

    assert (found_lower, found_upper) == (lower, upper)
    assert found_coverage == pytest.approx(coverage)


def test_intervals_need_two_values() -> None:
    with pytest.raises(ValueError, match="two values"):
        order_statistic_interval([3.0], 0.8)


def test_stated_coverage_holds_on_simulated_hours() -> None:
    """The coverage a range claims is the coverage it gets, across history lengths."""

    rng = random.Random(5)
    for n in (5, 9, 20, 28):
        hits = trials = 0
        claimed = 0.0
        for _ in range(4000):
            past = [rng.lognormvariate(4, 1) for _ in range(n)]
            lower, upper, claimed = order_statistic_interval(past, 0.8)
            outcome = rng.lognormvariate(4, 1)
            hits += lower <= outcome <= upper
            trials += 1
        assert hits / trials == pytest.approx(claimed, abs=0.025), n


def test_history_scores_fall_gradually() -> None:
    def factor(days: int) -> float:
        weights = [0.5 ** (k / 7) for k in range(1, days + 1)]
        return history_driver(weights, 28).factor

    factors = [factor(days) for days in (28, 14, 7, 3, 1)]

    assert factors == sorted(factors, reverse=True)
    assert level_for(factors[0]) == "high"
    assert level_for(factor(5)) == "medium"
    assert level_for(factor(2)) == "low"
    assert history_driver([], 28) == ConfidenceDriver(
        name="history", factor=0.0, detail="No past data for this hour."
    )
    assert history_driver([1.0] * 28, 28).detail == "Based on all 28 recent days of this hour."


def inputs(collected: set[datetime]) -> ForecastInputs:
    return ForecastInputs(TEN, THROUGH - 72 * HOUR, THROUGH, collected=frozenset(collected))


@pytest.mark.parametrize(
    ("missing_hours", "factor"),
    [(0, 1.0), (1, 1.0), (2, 0.75), (11, 0.75), (12, 0.45), (40, 0.45)],
)
def test_freshness(missing_hours: int, factor: float) -> None:
    latest = THROUGH - (missing_hours + 1) * HOUR
    collected = {latest - n * HOUR for n in range(24)}

    driver = freshness_driver(inputs(collected))

    assert driver.factor == factor
    if factor < 1:
        assert driver.detail == (
            f"No data for the last {missing_hours} hours, so current conditions are unknown."
        )


def test_no_data_at_all_is_not_fresh() -> None:
    assert freshness_driver(inputs(set())).factor == 0.0


def test_solar_match() -> None:
    assert solar_match_driver(disturbed=False, matched=False).factor == 1.0
    assert solar_match_driver(disturbed=True, matched=True).factor == 1.0
    unmatched = solar_match_driver(disturbed=True, matched=False)
    assert unmatched.factor == 0.6 and "no hour like it" in unmatched.detail


def test_the_score_is_the_product_and_reasons_lead_with_the_largest_effect() -> None:
    drivers = (
        ConfidenceDriver(name="history", factor=0.8, detail="history"),
        ConfidenceDriver(name="freshness", factor=0.45, detail="stale"),
        ConfidenceDriver(name="solar_match", factor=1.0, detail="fine"),
    )

    confidence = score_confidence(drivers, history_hours=20, coverage=0.7)

    assert confidence.score == pytest.approx(0.36)
    assert confidence.level == "low"
    assert confidence.reasons == ("stale", "history")
    assert confidence.drivers == drivers
    assert (
        score_confidence(drivers[:1], history_hours=1, coverage=1, quantified=False).level == "low"
    )


def test_levels() -> None:
    assert level_for(HIGH) == "high"
    assert level_for(HIGH - 0.01) == level_for(MEDIUM) == "medium"
    assert level_for(MEDIUM - 0.01) == "low"
    assert effective_samples([2.0, 2.0]) == 2
