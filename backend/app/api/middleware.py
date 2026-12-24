import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from fastapi import Request, Response

from app.ai.guard.usage import Usage, UsageRecorder
from app.config import get_settings
from app.logging.context import log_context
from app.logging.logger import get_logger
from app.observability.metrics import HTTP_REQUESTS_IN_FLIGHT, record_http_request
from app.replay.monitoring import replay_monitor

logger = get_logger(__name__)

REPLAY_PATH_PREFIX = "/api/v1/replay/"
_QUIET_HEALTH_PATHS = frozenset({"/health"})
_METRICS_PATH = "/metrics"


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) else "unmatched"


async def metrics_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Record Prometheus API latency, request counts, in-flight gauge, and errors."""

    if request.url.path == _METRICS_PATH:
        return await call_next(request)

    method = request.method.upper()
    started = time.monotonic()
    HTTP_REQUESTS_IN_FLIGHT.labels(method=method).inc()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        HTTP_REQUESTS_IN_FLIGHT.labels(method=method).dec()
        record_http_request(
            method=method,
            route=_route_template(request),
            status_code=status_code,
            duration_seconds=time.monotonic() - started,
        )


async def request_id_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    request.state.request_id = request_id
    started = time.monotonic()

    with log_context(request_id=request_id):
        try:
            response = await call_next(request)
        except Exception as error:
            if get_settings().radio_atlas_http_access_log_enabled:
                duration_ms = round((time.monotonic() - started) * 1000, 1)
                logger.error(
                    "HTTP request failed",
                    extra={
                        "event": "http_request",
                        "operation": "http",
                        "method": request.method,
                        "path": request.url.path,
                        "route": _route_template(request),
                        "status_code": 500,
                        "duration_ms": duration_ms,
                        "error_type": type(error).__name__,
                    },
                )
            raise

        response.headers["X-Request-ID"] = request_id
        if get_settings().radio_atlas_http_access_log_enabled:
            duration_ms = round((time.monotonic() - started) * 1000, 1)
            status_code = response.status_code
            extra = {
                "event": "http_request",
                "operation": "http",
                "method": request.method,
                "path": request.url.path,
                "route": _route_template(request),
                "status_code": status_code,
                "duration_ms": duration_ms,
            }
            if status_code >= 500:
                logger.error("HTTP request completed", extra=extra)
            elif status_code >= 400:
                logger.warning("HTTP request completed", extra=extra)
            elif request.url.path in _QUIET_HEALTH_PATHS:
                logger.debug("HTTP request completed", extra=extra)
            else:
                logger.info("HTTP request completed", extra=extra)

        return response


async def replay_metrics_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Count replay REST outcomes for /health/replay (WebSockets are counted by the stream)."""

    if not request.url.path.startswith(REPLAY_PATH_PREFIX):
        return await call_next(request)

    try:
        response = await call_next(request)
    except Exception:
        replay_monitor.record_request(500)
        raise

    replay_monitor.record_request(response.status_code)
    return response


AI_PATH_PREFIX = "/api/v1/qso-stories"


async def ai_usage_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Count requests to AI endpoints per day for /health/ai (Story 10.2).

    Endpoints are named by method and route template (``POST
    /qso-stories/{story_id}/flags``), never by the ids in the path. Server
    errors count as failures; refusals such as 404 and 422 don't, and nor
    does 503, which means stories are deliberately off.
    """

    if not request.url.path.startswith(AI_PATH_PREFIX):
        return await call_next(request)
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        template = getattr(route, "path", None) or "unmatched"
        name = f"{request.method} {template.removeprefix('/api/v1')}"
        await _usage_recorder().record(
            Usage(
                day=datetime.now(UTC).date(),
                kind="endpoint",
                name=name,
                requests=1,
                failures=int(status_code >= 500 and status_code != 503),
            )
        )


def _usage_recorder() -> UsageRecorder:
    from app.ai.guard.factory import get_usage_recorder

    return get_usage_recorder()
