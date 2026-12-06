"""Forecast confidence: honest ranges, data sufficiency and its drivers (Story 5.3).

Two separate questions:

- **How wide is the activity range?** ``order_statistic_interval`` uses
  distribution-free order statistics. Of ``n`` comparable past values, the
  range from the ``j``-th smallest to the ``j``-th largest contains a new
  value with probability ``(n + 1 - 2j) / (n + 1)`` when the hours are
  alike (exchangeable). The widest ``j`` giving at least the nominal
  coverage is used. With fewer than 9 values even the full range can't
  promise 80%, so the range states the coverage it has. A range never
  claims more than its data supports.
- **How far to trust the hour?** ``score_confidence`` multiplies drivers,
  each from 0 to 1:
  - ``history``: ``n_eff / (n_eff + HISTORY_HALF)``, from the effective
    number of days behind the hour. A short or patchy history scores
    lower gradually, not at a cliff.
  - ``freshness``: lowered when no data has arrived for the last hours (an
    ingestion outage): the newest conditions are unknown.
  - ``solar_match``: lowered when the field is disturbed and no past hour
    like this one was, so the history may not apply.
  The level follows the score: high from ``HIGH``, medium from ``MEDIUM``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from app.forecast.inputs import ForecastInputs
from app.forecast.models import (
    GRANULARITY,
    ConfidenceDriver,
    ConfidenceLevel,
    ForecastConfidence,
)

# A history worth this many days of the hour scores 0.5.
HISTORY_HALF = 5.0
HIGH = 0.65
MEDIUM = 0.4
# How long the newest data may be missing before it counts.
STALE_AFTER = timedelta(hours=2)
VERY_STALE_AFTER = timedelta(hours=12)
STALE_FACTOR = 0.75
VERY_STALE_FACTOR = 0.45
UNMATCHED_SOLAR_FACTOR = 0.6


def order_statistic_interval(values: Sequence[float], nominal: float) -> tuple[float, float, float]:
    """``(lower, upper, coverage)``: the narrowest order-statistic range reaching
    ``nominal`` coverage, or the full range and the coverage it has."""

    ordered = sorted(values)
    n = len(ordered)
    if n < 2:
        raise ValueError("an interval needs at least two values")
    j = 1
    while (n + 1 - 2 * (j + 1)) / (n + 1) >= nominal:
        j += 1
    coverage = (n + 1 - 2 * j) / (n + 1)
    return ordered[j - 1], ordered[n - j], coverage


def effective_samples(weights: Sequence[float]) -> float:
    """Kish's effective sample size: how many equal-weight samples these are worth."""

    squares = sum(weight * weight for weight in weights)
    return sum(weights) ** 2 / squares if squares else 0.0


def latest_collected(inputs: ForecastInputs) -> datetime | None:
    """The start of the newest hour with data, if any."""

    hour = inputs.data_through - GRANULARITY
    while hour >= inputs.history_start:
        if inputs.known(hour):
            return hour
        hour -= GRANULARITY
    return None


def freshness_driver(inputs: ForecastInputs) -> ConfidenceDriver:
    latest = latest_collected(inputs)
    if latest is None:
        return ConfidenceDriver(name="freshness", factor=0.0, detail="No recent data at all.")
    missing = inputs.data_through - (latest + GRANULARITY)
    hours = int(missing / GRANULARITY)
    if missing >= VERY_STALE_AFTER:
        factor = VERY_STALE_FACTOR
    elif missing >= STALE_AFTER:
        factor = STALE_FACTOR
    else:
        return ConfidenceDriver(name="freshness", factor=1.0, detail="Data is up to date.")
    return ConfidenceDriver(
        name="freshness",
        factor=factor,
        detail=f"No data for the last {hours} hours, so current conditions are unknown.",
    )


def history_driver(
    weights: Sequence[float], lookback_days: int, half: float = HISTORY_HALF
) -> ConfidenceDriver:
    n_eff = effective_samples(weights)
    factor = n_eff / (n_eff + half)
    if not weights:
        detail = "No past data for this hour."
    elif len(weights) == lookback_days:
        detail = f"Based on all {lookback_days} recent days of this hour."
    else:
        detail = f"Based on {len(weights)} of the last {lookback_days} days of this hour."
    return ConfidenceDriver(name="history", factor=factor, detail=detail)


def solar_match_driver(disturbed: bool, matched: bool) -> ConfidenceDriver:
    if disturbed and not matched:
        return ConfidenceDriver(
            name="solar_match",
            factor=UNMATCHED_SOLAR_FACTOR,
            detail="The geomagnetic field is disturbed, and the history has no hour like it.",
        )
    if disturbed:
        detail = "The field is disturbed; past disturbed hours guide this hour."
    else:
        detail = "Solar conditions don't call for an adjustment."
    return ConfidenceDriver(name="solar_match", factor=1.0, detail=detail)


def level_for(score: float) -> ConfidenceLevel:
    return "high" if score >= HIGH else "medium" if score >= MEDIUM else "low"


def score_confidence(
    drivers: Sequence[ConfidenceDriver],
    *,
    history_hours: int,
    coverage: float,
    quantified: bool = True,
) -> ForecastConfidence:
    """The confidence from its drivers. Without an activity range it is low."""

    score = 1.0
    for driver in drivers:
        score *= driver.factor
    level = level_for(score) if quantified else "low"
    limiting = sorted((d for d in drivers if d.factor < 1), key=lambda d: d.factor)
    return ForecastConfidence(
        level=level,
        score=score,
        history_hours=history_hours,
        coverage=coverage,
        reasons=tuple(driver.detail for driver in limiting),
        drivers=tuple(drivers),
    )
