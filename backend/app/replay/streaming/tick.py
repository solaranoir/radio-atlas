from dataclasses import dataclass
from datetime import datetime, timedelta

from app.replay.session.models import ReplayState
from app.replay.session.service import ReplaySessionService
from app.replay.streaming.coordinator import ReplayStreamCoordinator
from app.replay.streaming.models import ReplayObservationPage


class ReplaySessionGone(Exception):
    """The session no longer exists, for example deleted after expiring."""


@dataclass(frozen=True)
class ReplayStreamTick:
    position: datetime
    state: ReplayState
    page: ReplayObservationPage


def run_replay_stream_tick(
    *,
    session_id: str,
    elapsed: timedelta,
    now: datetime,
    service: ReplaySessionService,
    coordinator: ReplayStreamCoordinator,
) -> ReplayStreamTick | None:
    """Advance a playing session one tick and fetch its new window.

    Returns None when the session isn't playing (nothing to send). Raises
    ``ReplaySessionGone`` when the session no longer exists.
    """

    replay_session = service.get_session(session_id)

    if replay_session is None:
        raise ReplaySessionGone(session_id)

    if replay_session.state is not ReplayState.PLAYING:
        return None

    window_start = replay_session.position

    advanced_session = service.advance_session(
        session_id,
        elapsed=elapsed,
        now=now,
    )

    if advanced_session is None:
        raise ReplaySessionGone(session_id)

    window_end = advanced_session.position

    if window_end == window_start:
        page = ReplayObservationPage(
            observations=[],
            next_cursor=None,
        )
    else:
        page = coordinator.fetch_window(
            start_time=window_start,
            end_time=window_end,
        )

    return ReplayStreamTick(
        position=window_end,
        state=advanced_session.state,
        page=page,
    )
