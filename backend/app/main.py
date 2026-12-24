# backend/app/main.py

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.exceptions import (
    RequestValidationError,
    ResponseValidationError,
)
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import OperationalError

from app.ai.prompts.library import get_prompt_library
from app.analytics.aggregation.runtime import run_aggregation_runtime
from app.api.errors import (
    APIError,
    api_error_handler,
    database_error_handler,
    request_validation_error_handler,
    response_validation_error_handler,
)
from app.api.middleware import (
    ai_usage_middleware,
    metrics_middleware,
    replay_metrics_middleware,
    request_id_middleware,
    response_cache_middleware,
    tracing_middleware,
)
from app.api.router import api_router
from app.api.routes.health import router as health_router
from app.api.routes.observability import metrics_router
from app.api.routes.version import version_router
from app.config import get_settings
from app.ingestion.runtime import run_ingestion_runtime
from app.logging.logger import configure_logging
from app.observability.tracing import configure_tracing
from app.performance.caching.manager import build_response_cache


@asynccontextmanager
async def lifespan(
    _app: FastAPI,
) -> AsyncIterator[None]:
    # Fail the deploy, not a visitor's request, on a bad template or selection.
    get_prompt_library()

    ingestion_task = (
        asyncio.create_task(run_ingestion_runtime(), name="radio-atlas-ingestion")
        if get_settings().radio_atlas_ingestion_enabled
        else None
    )

    aggregation_task = (
        asyncio.create_task(run_aggregation_runtime(), name="radio-atlas-aggregation")
        if get_settings().radio_atlas_aggregation_enabled
        else None
    )

    try:
        yield
    finally:
        if aggregation_task is not None:
            aggregation_task.cancel()
            with suppress(asyncio.CancelledError):
                await aggregation_task
        if ingestion_task is not None:
            ingestion_task.cancel()
            with suppress(asyncio.CancelledError):
                await ingestion_task


def create_app() -> FastAPI:
    settings = get_settings()
    service_name = settings.radio_atlas_service_name or "radio-atlas-api"
    configure_logging(
        level=settings.radio_atlas_log_level,
        service=service_name,
        env=settings.radio_atlas_env,
    )
    configure_tracing(
        service=service_name,
        env=settings.radio_atlas_env,
        enabled=settings.radio_atlas_tracing_enabled,
        otlp_endpoint=settings.otel_exporter_otlp_endpoint or None,
        sample_rate=settings.radio_atlas_tracing_sample_rate,
    )

    app = FastAPI(
        title="SolaraSphere: Radio Atlas API",
        version="0.1.0",
        description=(
            "Radio Atlas Phase 1 API for normalized amateur-radio "
            "observations, solar conditions, and station data."
        ),
        lifespan=lifespan,
    )
    app.state.response_cache = build_response_cache(settings)

    app.include_router(api_router)
    app.include_router(health_router)
    app.include_router(metrics_router)
    app.include_router(version_router)

    app.middleware("http")(response_cache_middleware)
    app.middleware("http")(replay_metrics_middleware)
    app.middleware("http")(ai_usage_middleware)
    app.middleware("http")(metrics_middleware)
    app.middleware("http")(request_id_middleware)
    app.middleware("http")(tracing_middleware)

    app.add_exception_handler(
        APIError,
        api_error_handler,
    )

    app.add_exception_handler(
        OperationalError,
        database_error_handler,
    )

    app.add_exception_handler(
        RequestValidationError,
        request_validation_error_handler,
    )

    app.add_exception_handler(
        ResponseValidationError,
        response_validation_error_handler,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().radio_atlas_cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    return app


app = create_app()
