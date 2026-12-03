import uuid
from collections.abc import Awaitable, Callable

from fastapi import Request, Response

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
