"""The forecast model interface (Phase 4 Story 5.1, ADR-005).

A model turns a request and its inputs into a ``Forecast``. Models are
interchangeable: the baseline statistical model (Story 5.2), and later
VOACAP or machine-learning models, implement the same interface, and the
service, API and UI don't know which one ran.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import timedelta

from app.forecast.inputs import ForecastInputs
from app.forecast.models import (
    MAX_HORIZON_HOURS,
    BandTarget,
    Forecast,
    ForecastRequest,
    ModelInfo,
    StationTarget,
)


class ForecastModel(ABC):
    #: Identifies the model in forecasts and settings, e.g. ``seasonal_baseline``.
    name: str
    #: Changes whenever the model's output for the same inputs could change.
    version: str
    #: How much history before ``as_of`` the model needs.
    history: timedelta
    max_horizon_hours: int = MAX_HORIZON_HOURS

    @property
    def info(self) -> ModelInfo:
        return ModelInfo(name=self.name, version=self.version)

    def supports(self, target: BandTarget | StationTarget) -> bool:
        """Whether the model can forecast this kind of target."""

        return True

    @abstractmethod
    async def forecast(self, request: ForecastRequest, inputs: ForecastInputs) -> Forecast:
        """The forecast for ``request``, from ``inputs`` only.

        Async so a model can call out (a VOACAP service, an ML endpoint);
        statistical models just compute.
        """


class ForecastUnavailableError(Exception):
    """No forecast can be made for this request."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
