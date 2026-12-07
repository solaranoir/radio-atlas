"""The forecast contract (Phase 4 Story 5.1). See docs/architecture/Forecast_Engine.md.

Every forecast model, whatever its method, takes a ``ForecastRequest`` and
``ForecastInputs`` and returns a ``Forecast`` in this shape, so the API, the
UI, storage and evaluation never depend on how a forecast was made
(ADR-005).

- Granularity: UTC clock hours, the grain of the Phase 3 rollups.
- Horizon: whole hours, the first starting at or after ``as_of``, ending at
  most ``MAX_HORIZON_HOURS`` after it.
- Each hour: the probability the target is open (``outcomes.py`` defines
  open, so forecasts can be scored against what happened), the expected
  activity with an uncertainty interval, and a confidence with its reasons.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

GRANULARITY = timedelta(hours=1)
MAX_HORIZON_HOURS = 48

ConfidenceLevel = Literal["high", "medium", "low"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def _utc(value: datetime, name: str) -> datetime:
    if value.tzinfo is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(UTC)


def is_hour(value: datetime) -> bool:
    return value.minute == 0 and value.second == 0 and value.microsecond == 0


def floor_hour(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def ceil_hour(value: datetime) -> datetime:
    floored = floor_hour(value)
    return floored if floored == value else floored + GRANULARITY


# What is forecast


class BandTarget(_Frozen):
    """Activity on one band and mode (``analytics_band_hourly``)."""

    kind: Literal["band"] = "band"
    band: str = Field(min_length=1, max_length=16)
    mode: str = Field(min_length=1, max_length=16)

    def label(self) -> str:
        return f"{self.band} {self.mode}"


class StationTarget(_Frozen):
    """One station sending or being heard (``analytics_station_hourly``)."""

    kind: Literal["station"] = "station"
    callsign: str = Field(min_length=1, max_length=32)
    direction: Literal["sender", "receiver"]

    @field_validator("callsign")
    @classmethod
    def _upper(cls, value: str) -> str:
        return value.upper()

    def label(self) -> str:
        return f"{self.callsign} ({self.direction})"


ForecastTarget = Annotated[BandTarget | StationTarget, Field(discriminator="kind")]


class ForecastRequest(_Frozen):
    target: ForecastTarget
    # When the forecast is made. Models see only data from before this.
    as_of: datetime
    horizon_hours: int = Field(ge=1, le=MAX_HORIZON_HOURS)

    @field_validator("as_of")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return _utc(value, "as_of")

    @property
    def start(self) -> datetime:
        """The first forecast hour: the next whole hour at or after ``as_of``."""

        return ceil_hour(self.as_of)

    @property
    def end(self) -> datetime:
        return self.start + self.horizon_hours * GRANULARITY

    def hours(self) -> list[datetime]:
        return [self.start + n * GRANULARITY for n in range(self.horizon_hours)]


# What a forecast says


class ActivityInterval(_Frozen):
    """Reports expected in the hour: a central value and a range."""

    expected: float = Field(ge=0)
    lower: float = Field(ge=0)
    upper: float = Field(ge=0)
    # The share of outcomes the range is meant to contain (0.8: 80%).
    coverage: float = Field(gt=0, lt=1)

    @model_validator(mode="after")
    def _ordered(self) -> ActivityInterval:
        if not self.lower <= self.expected <= self.upper:
            raise ValueError("the interval must satisfy lower <= expected <= upper")
        if not all(math.isfinite(v) for v in (self.expected, self.lower, self.upper)):
            raise ValueError("interval values must be finite")
        return self


DriverName = Literal["history", "freshness", "solar_match"]


class ConfidenceDriver(_Frozen):
    """One thing that limits trust in a forecast hour (Story 5.3).

    ``factor`` is 1 when it costs nothing; the score is the product of all
    drivers' factors. ``detail`` says what was found, in words for visitors.
    """

    name: DriverName
    factor: float = Field(ge=0, le=1)
    detail: str


class ForecastConfidence(_Frozen):
    """How far to trust an hour's forecast, and why (Story 5.3).

    ``level`` is what the UI shows. ``score`` orders forecasts within a
    level. ``drivers`` are what set the score; ``reasons`` are the details
    of those that lowered it, the largest effect first.
    """

    level: ConfidenceLevel
    score: float = Field(ge=0, le=1)
    history_hours: int = Field(ge=0)
    # Of the comparable past hours the model looked at, the share with data.
    coverage: float | None = Field(default=None, ge=0, le=1)
    reasons: tuple[str, ...] = ()
    drivers: tuple[ConfidenceDriver, ...] = ()


class ForecastHour(_Frozen):
    start: datetime
    # P(open) under the forecast's opening definition.
    opening_probability: float = Field(ge=0, le=1)
    # None when the model can't quantify activity; confidence is then low.
    activity: ActivityInterval | None
    confidence: ForecastConfidence

    @field_validator("start")
    @classmethod
    def _hour(cls, value: datetime) -> datetime:
        value = _utc(value, "start")
        if not is_hour(value):
            raise ValueError("forecast hours start on the hour")
        return value

    @model_validator(mode="after")
    def _unquantified_is_low(self) -> ForecastHour:
        if self.activity is None and self.confidence.level != "low":
            raise ValueError("an hour without an activity interval must have low confidence")
        return self

    @property
    def end(self) -> datetime:
        return self.start + GRANULARITY


class ModelInfo(_Frozen):
    """Which model made a forecast, versioned like detectors and prompts."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    version: str = Field(pattern=r"^[a-z0-9][a-z0-9.\-]*$")


class Forecast(_Frozen):
    target: ForecastTarget
    issued_at: datetime
    # The newest data the model used: nothing at or after this was seen.
    data_through: datetime
    model: ModelInfo
    # The opening definition probabilities refer to (outcomes.py), and for
    # a band the reports an hour it takes to be open under it.
    opening_definition: str
    opening_threshold: float | None = Field(default=None, ge=0)
    hours: tuple[ForecastHour, ...] = Field(min_length=1)
    # When a newer forecast would differ: the next hour's rollups.
    expires_at: datetime
    # Plain statements of what the model did, for the UI and QSO-style
    # explanations, e.g. "Based on the same hour over the last 28 days."
    method_notes: tuple[str, ...] = ()

    @field_validator("issued_at", "data_through", "expires_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return _utc(value, "time")

    @model_validator(mode="after")
    def _hourly(self) -> Forecast:
        for previous, current in zip(self.hours, self.hours[1:], strict=False):
            if current.start - previous.start != GRANULARITY:
                raise ValueError("forecast hours must be consecutive")
        if self.data_through > self.issued_at:
            raise ValueError("a forecast can't use data from after it was issued")
        if self.hours[0].start < self.issued_at - GRANULARITY:
            raise ValueError("forecast hours can't be in the past")
        return self


class ForecastContractError(ValueError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = tuple(problems)


def check_forecast(request: ForecastRequest, forecast: Forecast) -> list[str]:
    """Every way ``forecast`` doesn't answer ``request``; empty if none."""

    problems: list[str] = []
    if forecast.target != request.target:
        problems.append("the forecast is for a different target")
    if [hour.start for hour in forecast.hours] != request.hours():
        problems.append(
            f"the forecast must cover {request.horizon_hours} hour(s) from "
            f"{request.start.isoformat()}"
        )
    if forecast.issued_at != request.as_of:
        problems.append("issued_at must be the request's as_of")
    if forecast.data_through > request.as_of:
        problems.append("the forecast used data from after as_of")
    return problems
