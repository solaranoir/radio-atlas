from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

from app.replay.session.models import ReplaySession
from app.replay.streaming.coordinator import MAX_FRAME_OBSERVATIONS, ReplayStreamCoordinator
from app.replay.streaming.models import ReplayObservationPage


def test_advance_fetches_observations_for_advanced_window() -> None:
    replay_session = ReplaySession.create(
        session_id="test-session",
        start_time=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        end_time=datetime(2026, 9, 1, 11, 0, tzinfo=UTC),
        now=datetime(2026, 9, 30, 12, 0, tzinfo=UTC),
    )
    replay_session.play(
        now=datetime(2026, 9, 30, 12, 1, tzinfo=UTC),
    )

    source = MagicMock()
    page = ReplayObservationPage(
        observations=[],
        next_cursor=None,
    )
    source.fetch_latest.return_value = page

    coordinator = ReplayStreamCoordinator(
        source=source,
    )

    result = coordinator.advance(
        replay_session,
        elapsed=timedelta(seconds=10),
        now=datetime(2026, 9, 30, 12, 1, 10, tzinfo=UTC),
    )

    assert result == page
    assert replay_session.position == datetime(
        2026,
        9,
        1,
        10,
        0,
        10,
        tzinfo=UTC,
    )

    source.fetch_latest.assert_called_once_with(
        start_time=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        end_time=datetime(2026, 9, 1, 10, 0, 10, tzinfo=UTC),
        limit=MAX_FRAME_OBSERVATIONS,
    )


def test_advance_does_not_fetch_when_session_is_paused() -> None:
    replay_session = ReplaySession.create(
        session_id="test-session",
        start_time=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        end_time=datetime(2026, 9, 1, 11, 0, tzinfo=UTC),
        now=datetime(2026, 9, 30, 12, 0, tzinfo=UTC),
    )

    source = MagicMock()

    coordinator = ReplayStreamCoordinator(
        source=source,
    )

    result = coordinator.advance(
        replay_session,
        elapsed=timedelta(seconds=10),
        now=datetime(2026, 9, 30, 12, 0, 10, tzinfo=UTC),
    )

    assert result == ReplayObservationPage(
        observations=[],
        next_cursor=None,
    )
    assert replay_session.position == replay_session.start_time
    source.fetch_latest.assert_not_called()


def test_advance_clamps_fetch_window_at_session_end() -> None:
    replay_session = ReplaySession.create(
        session_id="test-session",
        start_time=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        end_time=datetime(2026, 9, 1, 10, 0, 15, tzinfo=UTC),
        now=datetime(2026, 9, 30, 12, 0, tzinfo=UTC),
    )
    replay_session.play(
        now=datetime(2026, 9, 30, 12, 1, tzinfo=UTC),
    )

    source = MagicMock()
    page = ReplayObservationPage(
        observations=[],
        next_cursor=None,
    )
    source.fetch_latest.return_value = page

    coordinator = ReplayStreamCoordinator(
        source=source,
    )

    result = coordinator.advance(
        replay_session,
        elapsed=timedelta(seconds=30),
        now=datetime(2026, 9, 30, 12, 1, 30, tzinfo=UTC),
    )

    assert result == page
    assert replay_session.position == replay_session.end_time
    assert replay_session.state.value == "completed"

    source.fetch_latest.assert_called_once_with(
        start_time=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        end_time=replay_session.end_time,
        limit=MAX_FRAME_OBSERVATIONS,
    )


def test_fetch_window_retrieves_observations_without_advancing_session() -> None:
    start_time = datetime(2026, 9, 1, 10, 0, tzinfo=UTC)
    end_time = datetime(2026, 9, 1, 10, 0, 10, tzinfo=UTC)

    observation = MagicMock()
    page = ReplayObservationPage(
        observations=[observation],
        next_cursor=None,
    )

    source = MagicMock()
    source.fetch_latest.return_value = page

    coordinator = ReplayStreamCoordinator(
        source=source,
    )

    result = coordinator.fetch_window(
        start_time=start_time,
        end_time=end_time,
    )

    assert result == page
    source.fetch_latest.assert_called_once_with(
        start_time=start_time,
        end_time=end_time,
        limit=MAX_FRAME_OBSERVATIONS,
    )
