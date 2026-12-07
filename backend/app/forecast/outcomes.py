"""What "open" means, so forecasts can be scored against what happened (Stories 5.1, 5.4).

A forecast's ``opening_probability`` is the probability that the hour meets
this definition. It is measured from the same rollups the models learn
from, so backtests (Story 5.4) and calibration (Epic 7) score every model
the same way. The definition is versioned: forecasts name the version they
used, and a changed rule is a new version.

``opening-v2`` (Story 5.4). PSK Reporter is worldwide: every ingested band
is heard somewhere in every hour, even at its quietest (thousands of
reports an hour on 10m at 03 UTC). A fixed threshold (``opening-v1``: 10
reports from 3 senders) was met in every hour and said nothing. What
varies is how strongly a band is open: 10m swings 27 times from its
quietest hour to its peak. So a band is open in an hour when it reaches a
share of its own typical daily peak. A station is active when it is in at
least one report.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.forecast.models import BandTarget, StationTarget, floor_hour

OPENING_DEFINITION = "opening-v2"

# A band is open at this share of its typical daily peak.
PEAK_SHARE = 0.25
# The typical peak: the median of daily peaks over this many days.
PEAK_DAYS = 28
# A day's peak counts only if most of the day was collected: an outage
# could have hidden it.
MIN_DAY_HOURS = 18
# Fewer usable days than this: the band's usual peak isn't known yet.
MIN_PEAK_DAYS = 3
# A station is active when it is in at least this many reports.
STATION_MIN_REPORTS = 1

DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
# History every forecast is given, so its threshold can be set.
OPENING_HISTORY = (PEAK_DAYS + 1) * DAY


@dataclass(frozen=True)
class HourlyActivity:
    """One hour of a target's rollup. ``stations`` is senders for a band,
    counterparties for a station."""

    start: datetime
    reports: int
    stations: int


def opening_threshold(
    activity: Sequence[HourlyActivity],
    collected: Callable[[datetime], bool],
    end: datetime,
) -> float | None:
    """Reports an hour a band needs to be open, from complete days before ``end``.

    The median of the daily peaks (busiest hour) of the last ``PEAK_DAYS``
    whole UTC days that had ``MIN_DAY_HOURS`` collected, times
    ``PEAK_SHARE``. None with fewer than ``MIN_PEAK_DAYS`` such days.
    """

    by_hour = {row.start: row.reports for row in activity}
    last_day = floor_hour(end).replace(hour=0)
    peaks = []
    for n in range(1, PEAK_DAYS + 1):
        day = last_day - n * DAY
        hours = [day + h * HOUR for h in range(24)]
        if sum(collected(hour) for hour in hours) < MIN_DAY_HOURS:
            continue
        peaks.append(max(by_hour.get(hour, 0) for hour in hours))
    if len(peaks) < MIN_PEAK_DAYS:
        return None
    return PEAK_SHARE * statistics.median(peaks)


def is_open(
    target: BandTarget | StationTarget,
    activity: HourlyActivity | None,
    threshold: float | None = None,
) -> bool:
    """Whether the hour met the opening definition. No rollup row: no reports.

    Bands need the ``threshold`` from ``opening_threshold``.
    """

    reports = activity.reports if activity else 0
    if isinstance(target, StationTarget):
        return reports >= STATION_MIN_REPORTS
    if threshold is None:
        raise ValueError("a band's opening needs its threshold")
    return reports > 0 and reports >= threshold


def describe_opening(target: BandTarget | StationTarget, threshold: float | None = None) -> str:
    if isinstance(target, BandTarget):
        share = f"{PEAK_SHARE:.0%} of its typical daily peak"
        if threshold is None:
            return f"{target.label()} is open in an hour with at least {share}"
        return (
            f"{target.label()} is open in an hour with at least {threshold:,.0f} reports ({share})"
        )
    verb = "heard" if target.direction == "sender" else "hearing others"
    return f"{target.callsign} is active in an hour when it is {verb} at least once"
