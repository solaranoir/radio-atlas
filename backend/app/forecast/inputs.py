"""What a forecast model is given (Story 5.1).

Models never query the database. The service loads their history up to
``as_of`` and passes it in, so a model can't see the future, and a backtest
can replay any past moment by loading history as it was then (Story 5.4).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

from app.forecast.models import BandTarget, StationTarget
from app.forecast.outcomes import HourlyActivity


@dataclass(frozen=True)
class SolarReading:
    observed_at: datetime
    observation_type: str  # kp_index, solar_flux, ...
    value: float


@dataclass(frozen=True)
class ForecastInputs:
    """A target's hourly history in ``[history_start, data_through)``.

    ``activity`` has a row for each hour with reports; hours without a row
    had none. Hours before ``ingestion_start`` weren't collected at all:
    models must treat them as unknown, not as closed.
    """

    target: BandTarget | StationTarget
    history_start: datetime
    data_through: datetime
    activity: Sequence[HourlyActivity] = ()
    solar: Sequence[SolarReading] = ()
    ingestion_start: datetime | None = None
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

        collected = self.ingestion_start is None or hour >= self.ingestion_start
        return self.history_start <= hour < self.data_through and collected
