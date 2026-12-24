"""The forecast API (Phase 4 Epic 6). See docs/api/Forecast_API.md."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict

from app.api.errors import APIError
from app.domain.observations import _validate_callsign
from app.forecast.base import ForecastUnavailableError
from app.forecast.cache import ForecastCache
from app.forecast.history import active_bands
from app.forecast.models import (
    MAX_HORIZON_HOURS,
    BandTarget,
    Forecast,
    ForecastContractError,
    ForecastHour,
    StationTarget,
)
from app.forecast.outcomes import describe_opening
from app.forecast.service import get_forecast_cache
from app.infrastructure.database.session import create_session

router = APIRouter(prefix="/forecasts", tags=["forecasts"])

# Bands with rollups this recently are forecast when no band is named.
ACTIVE_WITHIN = timedelta(days=2)

# Amateur band names as PSK Reporter reports them. A band on this list that
# isn't ingested is "unavailable"; a name not on it is a bad request.
AMATEUR_BANDS = frozenset(
    {
        "2200m", "630m", "160m", "80m", "60m", "40m", "30m", "20m", "17m", "15m",
        "12m", "10m", "6m", "4m", "2m", "1.25m", "70cm", "33cm", "23cm",
    }
)  # fmt: skip
MODE_PATTERN = re.compile(r"[A-Z0-9][A-Z0-9-]{0,15}")
MAX_SCOPES = 20

ModelParam = Literal["seasonal_baseline", "persistence"]
HorizonParam = Annotated[
    int,
    Query(
        description=f"Hours to forecast, from the next whole hour: 1 to {MAX_HORIZON_HOURS}.",
        json_schema_extra={"minimum": 1, "maximum": MAX_HORIZON_HOURS},
    ),
]
# Refusals that are about the request, not the target: a 422, not "unavailable".
REQUEST_ERRORS = {"horizon_too_long": "unsupported_horizon", "unknown_model": "unknown_model"}
FAILED_MESSAGE = "The forecast failed its consistency checks, so it isn't shown."


class _Response(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TargetResponse(_Response):
    kind: Literal["band", "station"]
    label: str
    band: str | None = None
    mode: str | None = None
    callsign: str | None = None
    direction: Literal["sender", "receiver"] | None = None


class ModelResponse(_Response):
    name: str
    version: str


class ForecastResponse(_Response):
    target: TargetResponse
    issued_at: datetime
    data_through: datetime
    expires_at: datetime
    model: ModelResponse
    opening_definition: str
    opening_threshold: float | None
    # What "open" means for this target, in words.
    opening_description: str
    method_notes: list[str]
    hours: list[ForecastHour]


class UnavailableResponse(_Response):
    target: TargetResponse
    reason: str
    message: str


class ForecastsResponse(_Response):
    forecasts: list[ForecastResponse]
    # Targets asked for that couldn't be forecast, and why.
    unavailable: list[UnavailableResponse]


def target_response(target: BandTarget | StationTarget) -> TargetResponse:
    if isinstance(target, BandTarget):
        return TargetResponse(kind="band", label=target.label(), band=target.band, mode=target.mode)
    return TargetResponse(
        kind="station",
        label=target.label(),
        callsign=target.callsign,
        direction=target.direction,
    )


def forecast_response(forecast: Forecast) -> ForecastResponse:
    return ForecastResponse(
        target=target_response(forecast.target),
        issued_at=forecast.issued_at,
        data_through=forecast.data_through,
        expires_at=forecast.expires_at,
        model=ModelResponse(name=forecast.model.name, version=forecast.model.version),
        opening_definition=forecast.opening_definition,
        opening_threshold=forecast.opening_threshold,
        opening_description=describe_opening(forecast.target, forecast.opening_threshold),
        method_notes=list(forecast.method_notes),
        hours=list(forecast.hours),
    )


FORECAST_CONCURRENCY_LIMIT = 4


async def run(
    cache: ForecastCache,
    targets: list[BandTarget | StationTarget],
    horizon_hours: int,
    model: str | None,
    response: Response,
) -> ForecastsResponse:
    check_horizon(horizon_hours)
    semaphore = asyncio.Semaphore(FORECAST_CONCURRENCY_LIMIT)

    async def evaluate(
        target: BandTarget | StationTarget,
    ) -> tuple[ForecastResponse | None, UnavailableResponse | None]:
        async with semaphore:
            try:
                forecast = await cache.forecast(target, horizon_hours=horizon_hours, model=model)
            except ForecastUnavailableError as error:
                if error.reason in REQUEST_ERRORS:
                    raise APIError(422, REQUEST_ERRORS[error.reason], str(error)) from error
                return (
                    None,
                    UnavailableResponse(
                        target=target_response(target), reason=error.reason, message=str(error)
                    ),
                )
            except ForecastContractError:
                # Logged by the service. One broken forecast shouldn't sink the rest.
                return (
                    None,
                    UnavailableResponse(
                        target=target_response(target),
                        reason="forecast_failed",
                        message=FAILED_MESSAGE,
                    ),
                )
            return forecast_response(forecast), None

    outcomes = await asyncio.gather(*(evaluate(target) for target in targets))
    forecasts: list[ForecastResponse] = []
    unavailable: list[UnavailableResponse] = []
    for forecast_item, unavailable_item in outcomes:
        if forecast_item is not None:
            forecasts.append(forecast_item)
        if unavailable_item is not None:
            unavailable.append(unavailable_item)
    # Answers, refusals included, hold until the next rollup.
    seconds = (cache.fresh_until() - cache.now()).total_seconds()
    response.headers["Cache-Control"] = f"public, max-age={max(int(seconds), 0)}"
    return ForecastsResponse(forecasts=forecasts, unavailable=unavailable)


def select_bands(
    active: list[tuple[str, str]], bands: list[str], modes: list[str]
) -> list[BandTarget | StationTarget]:
    """The band targets a request names.

    Nothing named: every active pair. Bands or modes named: the active
    pairs that match, plus any named band with none, so a band that isn't
    ingested is reported as unavailable rather than silently left out.
    """

    wanted_bands = {b.lower() for b in bands}
    wanted_modes = {m.upper() for m in modes}
    chosen = [
        (b, m)
        for b, m in active
        if (not wanted_bands or b in wanted_bands) and (not wanted_modes or m in wanted_modes)
    ]
    all_modes = sorted(wanted_modes or {m for _, m in active})
    for b in sorted(wanted_bands - {b for b, _ in chosen}):
        chosen += [(b, m) for m in all_modes or ["FT8"]]
    return [BandTarget(band=b, mode=m) for b, m in chosen]


def check_horizon(horizon_hours: int) -> None:
    if not 1 <= horizon_hours <= MAX_HORIZON_HOURS:
        raise APIError(
            422,
            "unsupported_horizon",
            f"horizon_hours must be between 1 and {MAX_HORIZON_HOURS}; got {horizon_hours}",
        )


def _invalid(name: str, value: object, message: str) -> RequestValidationError:
    return RequestValidationError(
        [{"type": "value_error", "loc": ("query", name), "msg": message, "input": value}]
    )


def clean_bands(values: list[str] | None) -> list[str]:
    values = values or []
    if len(values) > MAX_SCOPES:
        raise _invalid("band", values, f"At most {MAX_SCOPES} bands")
    bands = [value.strip().lower() for value in values]
    for band in bands:
        if band not in AMATEUR_BANDS:
            raise _invalid("band", band, f"Not an amateur band; one of {sorted(AMATEUR_BANDS)}")
    return bands


def clean_modes(values: list[str] | None) -> list[str]:
    values = values or []
    if len(values) > MAX_SCOPES:
        raise _invalid("mode", values, f"At most {MAX_SCOPES} modes")
    modes = [value.strip().upper() for value in values]
    for mode in modes:
        if not MODE_PATTERN.fullmatch(mode):
            raise _invalid("mode", mode, "A mode is 1 to 16 letters, digits or hyphens")
    return modes


def clean_callsign(value: str) -> str:
    try:
        return _validate_callsign(value)
    except ValueError as error:
        raise _invalid("callsign", value, str(error).capitalize()) from error


def _active(since: datetime) -> list[tuple[str, str]]:
    with create_session() as session:
        return active_bands(session, since)


def _error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, **extra}}


_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: {
        "description": (
            "A malformed parameter (validation_error), a horizon outside 1 to "
            f"{MAX_HORIZON_HOURS} hours (unsupported_horizon), or a model that "
            "can't forecast that far (unsupported_horizon)"
        ),
        "content": {
            "application/json": {
                "examples": {
                    "validation_error": {
                        "value": _error(
                            "validation_error",
                            "Request validation failed",
                            details=[
                                {
                                    "type": "value_error",
                                    "loc": ["query", "band"],
                                    "msg": "Not an amateur band; one of [...]",
                                    "input": "11m",
                                }
                            ],
                        )
                    },
                    "unsupported_horizon": {
                        "value": _error(
                            "unsupported_horizon",
                            f"horizon_hours must be between 1 and {MAX_HORIZON_HOURS}; got 72",
                        )
                    },
                }
            }
        },
    },
    500: {
        "description": "The response failed validation",
        "content": {
            "application/json": {
                "example": _error("response_validation_error", "Response validation failed")
            }
        },
    },
}


@router.get("/bands", response_model=ForecastsResponse, responses=_RESPONSES)
async def get_band_forecasts(
    response: Response,
    cache: Annotated[ForecastCache, Depends(get_forecast_cache)],
    band: Annotated[
        list[str] | None, Query(description="Bands to forecast, e.g. 10m. Repeatable.")
    ] = None,
    mode: Annotated[
        list[str] | None, Query(description="Modes to forecast, e.g. FT8. Repeatable.")
    ] = None,
    horizon_hours: HorizonParam = 24,
    model: Annotated[
        ModelParam | None, Query(description="Defaults to the configured model.")
    ] = None,
) -> ForecastsResponse:
    """Opening forecasts for bands, hour by hour.

    With no ``band`` or ``mode``, every band and mode with recent reports
    is forecast. Targets that can't be forecast (no history, a band that
    isn't ingested) are listed under ``unavailable`` with the reason.
    """

    bands, modes = clean_bands(band), clean_modes(mode)
    check_horizon(horizon_hours)
    since = cache.now() - ACTIVE_WITHIN
    active = await asyncio.to_thread(_active, since)
    targets = select_bands(active, bands, modes)
    return await run(cache, targets, horizon_hours, model, response)


@router.get("/stations", response_model=ForecastsResponse, responses=_RESPONSES)
async def get_station_forecasts(
    response: Response,
    cache: Annotated[ForecastCache, Depends(get_forecast_cache)],
    callsign: Annotated[str, Query(min_length=1, max_length=32, description="The station.")],
    direction: Annotated[
        Literal["sender", "receiver"],
        Query(description="sender: when it will be heard; receiver: when it will hear others."),
    ] = "sender",
    horizon_hours: HorizonParam = 24,
    model: Annotated[
        ModelParam | None, Query(description="Defaults to the configured model.")
    ] = None,
) -> ForecastsResponse:
    """When a station is likely to be active, hour by hour."""

    target = StationTarget(callsign=clean_callsign(callsign), direction=direction)
    return await run(cache, [target], horizon_hours, model, response)
