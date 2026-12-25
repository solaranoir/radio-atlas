"""Replay frames stay bounded at the fastest speed (issue #106).

At 3600x one stream tick covers an hour of history. A production peak hour
held about 950,000 spots (docs/deployment/Render.md), so an uncapped frame
would be hundreds of megabytes. Frames carry the newest
``MAX_FRAME_OBSERVATIONS`` spots in their window and say when they were cut.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.api.routes.replay import REPLAY_STREAM_TICK_INTERVAL, _next_frame
from app.infrastructure.database.models import Provider, Spot
from app.replay.session.service import ReplaySessionService
from app.replay.streaming.coordinator import MAX_FRAME_OBSERVATIONS, ReplayStreamCoordinator
from app.replay.streaming.source import ReplayObservationSource

pytestmark = pytest.mark.integration

HOUR_START = datetime(2026, 9, 22, 14, tzinfo=UTC)
FASTEST = 3600.0


def add_spots(session: Session, count: int) -> list[Spot]:
    """``count`` spots spread evenly across the hour from ``HOUR_START``."""

    provider = Provider(
        name=f"frame_cap_provider_{count}",
        display_name="Frame Cap Provider",
        provider_type="spot",
    )
    session.add(provider)
    session.flush()
    step = timedelta(hours=1) / count
    spots = [
        Spot(
            provider_id=provider.id,
            sequence_number=n,
            sender_callsign=f"CAP{n}",
            receiver_callsign="KK7QEA",
            frequency_hz=14_074_000,
            band="20m",
            mode="FT8",
            snr_db=-10,
            observed_at=HOUR_START + step * n,
        )
        for n in range(count)
    ]
    session.add_all(spots)
    session.flush()
    return spots


def playing_at_fastest(session: Session) -> tuple[str, ReplaySessionService]:
    service = ReplaySessionService(session)
    now = datetime.now(UTC)
    replay = service.create_session(
        start_time=HOUR_START, end_time=HOUR_START + timedelta(hours=2), now=now
    )
    service.set_session_speed(replay.session_id, speed=FASTEST, now=now)
    service.play_session(replay.session_id, now=now)
    return replay.session_id, service


def test_a_busy_hour_at_3600x_sends_only_the_newest_spots_and_says_so(
    db_session: Session,
) -> None:
    spots = add_spots(db_session, MAX_FRAME_OBSERVATIONS * 3)
    session_id, service = playing_at_fastest(db_session)
    coordinator = ReplayStreamCoordinator(source=ReplayObservationSource(db_session))

    built = _next_frame(session_id, service, coordinator)

    assert built is not None
    frame, count = built
    # One tick at 3600x is exactly the hour the spots fill.
    assert timedelta(hours=1) == FASTEST * REPLAY_STREAM_TICK_INTERVAL
    assert frame["position"] == (HOUR_START + timedelta(hours=1)).isoformat()
    assert count == len(frame["observations"]) == MAX_FRAME_OBSERVATIONS
    assert frame["truncated"] is True
    newest = [spot.id for spot in spots[-MAX_FRAME_OBSERVATIONS:]]
    assert [o["id"] for o in frame["observations"]] == newest
    # Bounded payload: 500 observations stay well under half a megabyte.
    assert len(json.dumps(frame)) < 500_000


def test_a_quiet_hour_at_3600x_is_sent_whole(db_session: Session) -> None:
    spots = add_spots(db_session, 40)
    session_id, service = playing_at_fastest(db_session)
    coordinator = ReplayStreamCoordinator(source=ReplayObservationSource(db_session))

    built = _next_frame(session_id, service, coordinator)

    assert built is not None
    frame, count = built
    assert count == 40
    assert frame["truncated"] is False
    assert [o["id"] for o in frame["observations"]] == [spot.id for spot in spots]
