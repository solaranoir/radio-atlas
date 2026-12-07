"""The forecast API (Phase 4 Epic 6). See docs/api/Forecast_API.md."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel

from app.forecast.base import ForecastUnavailableError
from app.forecast.cache import ForecastCache
from app.forecast.history import active_bands
from app.forecast.models import (
    MAX_HORIZON_HOURS,
    BandTarget,
    Forecast,
    ForecastHour,
    StationTarget,
)
from app.forecast.outcomes import describe_opening
from app.forecast.service import get_forecast_cache
from app.infrastructure.database.session import create_session

router = APIRouter(prefix="/forecasts", tags=["forecasts"])

# Bands with rollups this recently are forecast when no band is named.
ACTIVE_WITHIN = timedelta(days=2)

ModelParam = Literal["seasonal_baseline", "persistence"]
HorizonParam = Annotated[
    int,
    Query(ge=1, le=MAX_HORIZON_HOURS, description="Hours to forecast, from the next whole hour."),
]


class TargetResponse(BaseModel):
    kind: Literal["band", "station"]
    label: str
    band: str | None = None
    mode: str | None = None
    callsign: str | None = None
    direction: Literal["sender", "receiver"] | None = None


class ModelResponse(BaseModel):
    name: str
    version: str


class ForecastResponse(BaseModel):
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


class UnavailableResponse(BaseModel):
    target: TargetResponse
    reason: str
    message: str


class ForecastsResponse(BaseModel):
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


async def run(
    cache: ForecastCache,
    targets: list[BandTarget | StationTarget],
    horizon_hours: int,
    model: str | None,
    response: Response,
) -> ForecastsResponse:
    forecasts: list[ForecastResponse] = []
    unavailable: list[UnavailableResponse] = []
    for target in targets:
        try:
            forecast = await cache.forecast(target, horizon_hours=horizon_hours, model=model)
        except ForecastUnavailableError as error:
            unavailable.append(
                UnavailableResponse(
                    target=target_response(target), reason=error.reason, message=str(error)
                )
            )
            continue
        forecasts.append(forecast_response(forecast))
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


def _active(since: datetime) -> list[tuple[str, str]]:
    with create_session() as session:
        return active_bands(session, since)


_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: {"description": "Request validation error"},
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

    since = datetime.now(UTC) - ACTIVE_WITHIN
    active = await asyncio.to_thread(_active, since)
    targets = select_bands(active, band or [], mode or [])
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

    target = StationTarget(callsign=callsign, direction=direction)
    return await run(cache, [target], horizon_hours, model, response)
