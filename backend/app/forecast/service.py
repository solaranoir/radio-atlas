"""Making forecasts with a chosen model (Phase 4 Story 5.1, ADR-005).

The service owns everything a model shouldn't: which model runs, what
history it is given, and checking that what comes back is a valid answer
to the request. Callers (the forecast API, backtests) see only
``Forecast`` and ``ForecastUnavailableError``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from functools import lru_cache
from typing import TYPE_CHECKING

from app.analytics.aggregation.scheduler import HOURLY_RUN_OFFSET
from app.config import get_settings
from app.forecast.base import ForecastModel, ForecastUnavailableError
from app.forecast.baseline import SeasonalBaselineModel
from app.forecast.history import load_inputs
from app.forecast.inputs import ForecastInputs
from app.forecast.models import (
    BandTarget,
    Forecast,
    ForecastContractError,
    ForecastRequest,
    StationTarget,
    check_forecast,
    floor_hour,
)
from app.forecast.outcomes import OPENING_HISTORY
from app.forecast.persistence import PersistenceModel
from app.infrastructure.database.session import create_session
from app.logging.logger import get_logger

if TYPE_CHECKING:
    from app.forecast.cache import ForecastCache

logger = get_logger(__name__)

# Hourly rollups are built at :15 for the hour before, so at 10:20 the 09:00
# hour is the newest one complete.
ROLLUP_DELAY = HOURLY_RUN_OFFSET

LoadInputs = Callable[[BandTarget | StationTarget, datetime, datetime], ForecastInputs]


def data_through(as_of: datetime) -> datetime:
    """The end of the newest complete rollup hour at ``as_of``."""

    return floor_hour(as_of - ROLLUP_DELAY)


class ForecastService:
    def __init__(
        self,
        models: Mapping[str, ForecastModel],
        *,
        default: str,
        load: LoadInputs,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if default not in models:
            raise ValueError(f"default model {default!r} is not one of {sorted(models)}")
        for name, model in models.items():
            if model.name != name:
                raise ValueError(f"model {model.name!r} is registered as {name!r}")
        self._models = dict(models)
        self.default = default
        self._load = load
        self._now = now

    @property
    def models(self) -> list[str]:
        return sorted(self._models)

    async def forecast(
        self,
        target: BandTarget | StationTarget,
        *,
        horizon_hours: int,
        as_of: datetime | None = None,
        model: str | None = None,
    ) -> Forecast:
        """A checked forecast; ``ForecastUnavailableError`` if none can be made.

        ``as_of`` defaults to now; a past ``as_of`` gives the forecast as it
        would have been made then (backtests).
        """

        chosen = self._models.get(model or self.default)
        if chosen is None:
            raise ForecastUnavailableError("unknown_model", f"No forecast model {model!r}")
        if not chosen.supports(target):
            raise ForecastUnavailableError(
                "unsupported_target", f"{chosen.name} can't forecast {target.label()}"
            )
        if horizon_hours > chosen.max_horizon_hours:
            raise ForecastUnavailableError(
                "horizon_too_long",
                f"{chosen.name} forecasts at most {chosen.max_horizon_hours} hours ahead",
            )
        request = ForecastRequest(
            target=target,
            as_of=as_of or self._now(),
            horizon_hours=horizon_hours,
        )
        through = data_through(request.as_of)
        # At least the days the opening definition needs, whatever the model uses.
        history = max(chosen.history, OPENING_HISTORY)
        inputs = await asyncio.to_thread(self._load, target, through - history, through)
        if not inputs.activity:
            # A band that isn't ingested, or a station never heard, has no
            # rows at all: forecasting it "closed" with confidence would be wrong.
            raise ForecastUnavailableError(
                "no_history",
                f"No reports for {target.label()} in the {history.days} days before the forecast",
            )
        if isinstance(target, BandTarget) and inputs.opening_threshold() is None:
            raise ForecastUnavailableError(
                "no_history",
                f"Not enough complete days yet to know {target.label()}'s usual peak",
            )
        forecast = await chosen.forecast(request, inputs)
        problems = check_forecast(request, forecast)
        if forecast.data_through > through:
            problems.append("the forecast used rollups that weren't complete at as_of")
        if forecast.model != chosen.info:
            problems.append(f"the forecast names model {forecast.model}, not {chosen.info}")
        if problems:
            logger.error(
                "Forecast broke its contract",
                extra={"model": chosen.version, "problems": problems},
            )
            raise ForecastContractError(problems)
        return forecast


def load_from_database(
    target: BandTarget | StationTarget, history_start: datetime, through: datetime
) -> ForecastInputs:
    with create_session() as session:
        return load_inputs(session, target, history_start, through)


def default_models() -> dict[str, ForecastModel]:
    models: list[ForecastModel] = [SeasonalBaselineModel(), PersistenceModel()]
    return {model.name: model for model in models}


@lru_cache
def get_forecast_service() -> ForecastService:
    return ForecastService(
        default_models(),
        default=get_settings().radio_atlas_forecast_model,
        load=load_from_database,
    )


@lru_cache
def get_forecast_cache() -> ForecastCache:
    from app.forecast.cache import ForecastCache

    return ForecastCache(get_forecast_service())
