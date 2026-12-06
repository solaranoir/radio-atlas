"""What "open" means, so forecasts can be scored against what happened (Story 5.1).

A forecast's ``opening_probability`` is the probability that the hour's
activity meets this definition. It is measured from the same rollups the
models learn from, so backtests (Story 5.4) and calibration (Epic 7) score
every model the same way. The definition is versioned: changing a threshold
is a new version, and forecasts name the version they used.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.forecast.models import BandTarget, StationTarget

OPENING_DEFINITION = "opening-v1"

# A band is open when several stations are heard, not one busy beacon.
BAND_MIN_REPORTS = 10
BAND_MIN_SENDERS = 3
# A station is active when it is in at least one report.
STATION_MIN_REPORTS = 1


@dataclass(frozen=True)
class HourlyActivity:
    """One hour of a target's rollup. ``stations`` is senders for a band,
    counterparties for a station."""

    start: datetime
    reports: int
    stations: int


def is_open(target: BandTarget | StationTarget, activity: HourlyActivity | None) -> bool:
    """Whether the hour met the opening definition. No rollup row: no reports."""

    if activity is None:
        return False
    if isinstance(target, BandTarget):
        return activity.reports >= BAND_MIN_REPORTS and activity.stations >= BAND_MIN_SENDERS
    return activity.reports >= STATION_MIN_REPORTS


def describe_opening(target: BandTarget | StationTarget) -> str:
    if isinstance(target, BandTarget):
        return (
            f"{target.label()} is open in an hour with at least {BAND_MIN_REPORTS} reports "
            f"from at least {BAND_MIN_SENDERS} senders"
        )
    verb = "heard" if target.direction == "sender" else "hearing others"
    return f"{target.callsign} is active in an hour when it is {verb} at least once"
