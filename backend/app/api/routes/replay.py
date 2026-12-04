import asyncio
import time
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel

from app.api.dependencies import (
    get_replay_session_service,
    get_replay_stream_coordinator,
)
from app.api.errors import APIError
from app.logging.logger import get_logger
from app.replay.monitoring import replay_monitor
from app.replay.session.models import ReplaySession
from app.replay.session.service import ReplaySessionService
from app.replay.streaming.coordinator import ReplayStreamCoordinator
from app.replay.streaming.tick import run_replay_stream_tick

router = APIRouter(
    prefix="/replay",
    tags=["replay"],
)
REPLAY_STREAM_TICK_INTERVAL = timedelta(seconds=1)
logger = get_logger(__name__)


def _invalid_request(error: ValueError) -> APIError:
    """A request the session model rejects (empty window, seek outside it, speed <= 0)."""
    return APIError(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code="invalid_replay_request",
        message=str(error),
    )


class CreateReplaySessionRequest(BaseModel):
    start_time: datetime
    end_time: datetime


class ReplaySessionResponse(BaseModel):
    session_id: str
    start_time: datetime
    end_time: datetime
    position: datetime
    state: str
    speed: float
    created_at: datetime
    updated_at: datetime


class UpdateReplaySessionRequest(BaseModel):
    action: str
    position: datetime | None = None
    speed: float | None = None


class ReplayObservationResponse(BaseModel):
    id: int
    provider_id: int
    sequence_number: int | None
    sender_station_id: int | None
    receiver_station_id: int | None
    sender_callsign: str
    receiver_callsign: str
    sender_grid: str | None
    receiver_grid: str | None
    frequency_hz: int | None
    band: str | None
    mode: str
    snr_db: int | None
    observed_at: datetime
    transmitted_at: datetime | None
    sender_entity_id: int | None
    receiver_entity_id: int | None


@router.post(
    "/sessions",
    response_model=ReplaySessionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_replay_session(
    request: CreateReplaySessionRequest,
    service: Annotated[
        ReplaySessionService,
        Depends(get_replay_session_service),
    ],
) -> ReplaySession:
    try:
        return service.create_session(
            start_time=request.start_time,
            end_time=request.end_time,
            now=datetime.now(UTC),
        )
    except ValueError as error:
        raise _invalid_request(error) from error


@router.get(
    "/sessions/{session_id}",
    response_model=ReplaySessionResponse,
)
def get_replay_session(
    session_id: str,
    service: Annotated[
        ReplaySessionService,
        Depends(get_replay_session_service),
    ],
) -> ReplaySession:
    replay_session = service.get_session(session_id)

    if replay_session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Replay session not found",
        )

    return replay_session


@router.patch(
    "/sessions/{session_id}",
    response_model=ReplaySessionResponse,
)
def update_replay_session(
    session_id: str,
    request: UpdateReplaySessionRequest,
    service: Annotated[
        ReplaySessionService,
        Depends(get_replay_session_service),
    ],
) -> ReplaySession:
    if request.action == "play":
        replay_session = service.play_session(
            session_id,
            now=datetime.now(UTC),
        )
    elif request.action == "pause":
        replay_session = service.pause_session(
            session_id,
            now=datetime.now(UTC),
        )
    elif request.action == "seek":
        if request.position is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Position is required for seek",
            )

        try:
            replay_session = service.seek_session(
                session_id,
                position=request.position,
                now=datetime.now(UTC),
            )
        except ValueError as error:
            raise _invalid_request(error) from error
    elif request.action == "speed":
        if request.speed is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Speed is required for speed change",
            )

        try:
            replay_session = service.set_session_speed(
                session_id,
                speed=request.speed,
                now=datetime.now(UTC),
            )
        except ValueError as error:
            raise _invalid_request(error) from error
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported replay action",
        )

    if replay_session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Replay session not found",
        )

    return replay_session


@router.websocket("/sessions/{session_id}/stream")
async def stream_replay_session(
    websocket: WebSocket,
    session_id: str,
    service: Annotated[
        ReplaySessionService,
        Depends(get_replay_session_service),
    ],
    coordinator: Annotated[
        ReplayStreamCoordinator,
        Depends(get_replay_stream_coordinator),
    ],
) -> None:

    replay_session = service.get_session(session_id)

    await websocket.accept()

    if replay_session is None:
        # Counted like a 404 on a control request: normal after expiry.
        replay_monitor.record_request(404)
        await websocket.close(code=1008)
        return

    replay_monitor.stream_opened()
    failed = False
    try:
        await _stream_frames(websocket, session_id, replay_session, service, coordinator)
    except WebSocketDisconnect:
        pass
    except Exception:
        failed = True
        logger.error(
            "Replay stream failed",
            extra={"operation": "replay_stream", "session_id": session_id},
            exc_info=True,
        )
        with suppress(Exception):
            await websocket.close(code=1011)
    finally:
        replay_monitor.stream_closed(error=failed)


async def _wait_for_disconnect(websocket: WebSocket) -> None:
    """Return when the client disconnects. Other client messages are ignored."""

    while True:
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect":
            return


def _next_frame(
    session_id: str,
    service: ReplaySessionService,
    coordinator: ReplayStreamCoordinator,
) -> tuple[dict[str, Any], int] | None:
    """Advance the session one tick and build its frame (blocking: database work)."""

    tick = run_replay_stream_tick(
        session_id=session_id,
        elapsed=REPLAY_STREAM_TICK_INTERVAL,
        now=datetime.now(UTC),
        service=service,
        coordinator=coordinator,
    )
    if tick is None:
        return None
    observations = [
        ReplayObservationResponse.model_validate(
            observation,
            from_attributes=True,
        ).model_dump(mode="json")
        for observation in tick.page.observations
    ]
    frame = {
        "type": "observations",
        "session_id": session_id,
        "position": tick.position.isoformat(),
        "state": tick.state.value,
        "observations": observations,
        "truncated": tick.page.truncated,
    }
    return frame, len(observations)


async def _stream_frames(
    websocket: WebSocket,
    session_id: str,
    replay_session: ReplaySession,
    service: ReplaySessionService,
    coordinator: ReplayStreamCoordinator,
) -> None:
    await websocket.send_json(
        {
            "type": "session",
            "session_id": replay_session.session_id,
            "state": replay_session.state.value,
            "position": replay_session.position.isoformat(),
        }
    )
    # Watch for the client leaving even while nothing is sent (paused or
    # completed sessions); otherwise the loop would poll forever (#127).
    disconnected = asyncio.create_task(_wait_for_disconnect(websocket))
    try:
        while True:
            done, _ = await asyncio.wait(
                {disconnected},
                timeout=REPLAY_STREAM_TICK_INTERVAL.total_seconds(),
            )
            if done:
                return
            tick_started = time.monotonic()
            # Database work and serialization run in a thread so one busy
            # stream doesn't stall other streams, pings and requests (#126).
            built = await asyncio.to_thread(_next_frame, session_id, service, coordinator)
            if built is None:
                continue
            frame, observation_count = built
            await websocket.send_json(frame)
            # Advance, fetch, serialize and send: what playback waits on each second.
            replay_monitor.record_frame(time.monotonic() - tick_started, observation_count)
    finally:
        disconnected.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await disconnected
