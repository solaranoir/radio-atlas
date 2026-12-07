import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from fastapi import Request, Response

from app.ai.guard.usage import Usage, UsageRecorder
from app.replay.monitoring import replay_monitor

REPLAY_PATH_PREFIX = "/api/v1/replay/"


async def request_id_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())

    request.state.request_id = request_id

    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id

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
