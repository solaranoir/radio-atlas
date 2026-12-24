import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from fastapi import Request, Response
from opentelemetry.trace import SpanKind, Status, StatusCode

from app.ai.guard.usage import Usage, UsageRecorder
from app.config import get_settings
from app.logging.context import log_context
from app.logging.logger import get_logger
from app.observability.metrics import (
    HTTP_REQUESTS_IN_FLIGHT,
    record_cache_operation,
    record_http_request,
)
from app.observability.tracing import (
    extract_trace_context,
    inject_trace_headers,
    start_span,
)
from app.performance.caching.manager import CachedResponse, ResponseCacheManager
from app.replay.monitoring import replay_monitor

logger = get_logger(__name__)

REPLAY_PATH_PREFIX = "/api/v1/replay/"
_QUIET_HEALTH_PATHS = frozenset({"/health"})
_METRICS_PATH = "/metrics"


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) else "unmatched"


async def response_cache_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Serve and populate cached HTTP 200 GET responses for configured read-heavy routes."""

    if request.method.upper() != "GET":
        return await call_next(request)

    cache: ResponseCacheManager | None = getattr(request.app.state, "response_cache", None)
    if cache is None:
        return await call_next(request)

    policy = cache.policy_for(request.url.path)
    if policy is None:
        return await call_next(request)

    cache_control = request.headers.get("Cache-Control", "").lower()
    if "no-cache" in cache_control or "no-store" in cache_control:
        record_cache_operation(policy.namespace, "bypass")
        response = await call_next(request)
        response.headers["X-Cache"] = "BYPASS"
        return response

    query_items = request.query_params.multi_items()
    hit = cache.get(policy=policy, path=request.url.path, query_items=query_items)
    if hit is not None:
        return Response(
            content=hit.body,
            status_code=hit.status_code,
            media_type=hit.media_type,
            headers={
                "X-Cache": "HIT",
                "Cache-Control": f"public, max-age={policy.ttl_seconds}",
            },
        )

    response = await call_next(request)
    if response.status_code != 200:
        response.headers["X-Cache"] = "MISS"
        return response

    body_iterator = getattr(response, "body_iterator", None)
    if body_iterator is not None:
        chunks: list[bytes] = []
        async for chunk in body_iterator:
            chunks.append(chunk if isinstance(chunk, bytes) else bytes(chunk))
        body = b"".join(chunks)
    else:
        body = bytes(getattr(response, "body", b""))

    media_type = response.media_type or "application/json"
    cache.put(
        policy=policy,
        path=request.url.path,
        query_items=query_items,
        response=CachedResponse(
            status_code=response.status_code,
            media_type=media_type,
            body=body,
        ),
    )

    headers = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
    headers["X-Cache"] = "MISS"
    headers.setdefault("Cache-Control", f"public, max-age={policy.ttl_seconds}")
    return Response(
        content=body,
        status_code=response.status_code,
        headers=headers,
        media_type=media_type,
    )


async def tracing_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Trace incoming HTTP requests and propagate W3C traceparent headers."""

    if request.url.path == _METRICS_PATH or not get_settings().radio_atlas_tracing_enabled:
        return await call_next(request)

    method = request.method.upper()
    parent_context = extract_trace_context(request.headers)
    with start_span(
        f"{method} {request.url.path}",
        tracer_name="radio_atlas.api",
        kind=SpanKind.SERVER,
        attributes={
            "http.request.method": method,
            "url.path": request.url.path,
        },
        context=parent_context,
    ) as span:
        response = await call_next(request)
        route = _route_template(request)
        span.update_name(f"{method} {route}")
        span.set_attribute("http.route", route)
        span.set_attribute("http.response.status_code", response.status_code)
        request_id = getattr(request.state, "request_id", None)
        if isinstance(request_id, str) and request_id:
            span.set_attribute("radio_atlas.request_id", request_id)
        if response.status_code >= 500:
            span.set_status(Status(StatusCode.ERROR, f"HTTP {response.status_code}"))
        for header, value in inject_trace_headers().items():
            response.headers[header] = value
        return response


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
