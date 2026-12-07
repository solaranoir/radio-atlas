"""What a forecast model is given (Story 5.1).

Models never query the database. The service loads their history up to
``as_of`` and passes it in, so a model can't see the future, and a backtest
can replay any past moment by loading history as it was then (Story 5.4).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.forecast.models import BandTarget, StationTarget
from app.forecast.outcomes import HourlyActivity, opening_threshold


@dataclass(frozen=True)
class SolarReading:
    observed_at: datetime
    observation_type: str  # kp_index, solar_flux, ...
    value: float


@dataclass(frozen=True)
class ForecastInputs:
    """A target's hourly history in ``[history_start, data_through)``.

    ``activity`` has a row for each hour with reports; hours without a row
    had none. Hours that weren't collected (before ``ingestion_start``, or
    missing from ``collected`` during an outage) are unknown, not closed:
    models must skip them.
    """

    target: BandTarget | StationTarget
    history_start: datetime
    data_through: datetime
    activity: Sequence[HourlyActivity] = ()
    solar: Sequence[SolarReading] = ()
    ingestion_start: datetime | None = None
    # The hours in the window when ingestion was running (any band had a
    # rollup). None: assume every hour since ingestion_start was collected.
    collected: frozenset[datetime] | None = None
    _by_hour: dict[datetime, HourlyActivity] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        for row in self.activity:
            if not self.history_start <= row.start < self.data_through:
                raise ValueError(f"activity at {row.start} is outside the history window")
            self._by_hour[row.start] = row
        for reading in self.solar:
            if reading.observed_at >= self.data_through:
                raise ValueError(f"solar reading at {reading.observed_at} is after data_through")

    def at(self, hour: datetime) -> HourlyActivity | None:
        return self._by_hour.get(hour)

    def known(self, hour: datetime) -> bool:
        """Whether ``hour`` is in the history and was being collected."""

        if not self.history_start <= hour < self.data_through:
            return False
        if self.collected is not None:
            return hour in self.collected
        return self.ingestion_start is None or hour >= self.ingestion_start

    def opening_threshold(self) -> float | None:
        """For a band: reports an hour needed to count as open (outcomes.py)."""

        if isinstance(self.target, StationTarget):
            return None
        return opening_threshold(self.activity, self.known, self.data_through)

    def latest_solar(
        self, observation_type: str, at: datetime, max_age: timedelta
    ) -> SolarReading | None:
        """The newest reading of a type at or before ``at``, if recent enough."""

        found = None
        for reading in self.solar:
            if reading.observation_type != observation_type:
                continue
            if at - max_age <= reading.observed_at <= at:
                found = reading
        return found
