from unittest.mock import MagicMock, patch

from sqlalchemy.orm import Session

from app.ingestion.storage_guard import BYTES_PER_GB, SpotStorageGuard


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def session_reporting(*sizes_gb: float) -> MagicMock:
    session = MagicMock(spec=Session)
    session.execute.return_value.scalar_one.side_effect = [
        int(size * BYTES_PER_GB) for size in sizes_gb
    ]
    return session


def test_disabled_guard_never_queries() -> None:
    session = MagicMock(spec=Session)

    assert SpotStorageGuard(0).allows_writes(session)
    session.execute.assert_not_called()


def test_pauses_at_limit_and_logs_once() -> None:
    clock = Clock()
    guard = SpotStorageGuard(30, check_interval_seconds=60, clock=clock)
    session = session_reporting(29.9, 30.0, 31.0)

    with patch("app.ingestion.storage_guard.logger") as logger:
        assert guard.allows_writes(session)
        clock.now = 60
        assert not guard.allows_writes(session)
        clock.now = 120
        assert not guard.allows_writes(session)

    assert guard.paused
    logger.error.assert_called_once()
    assert logger.error.call_args.kwargs["extra"]["limit_gb"] == 30


def test_checks_size_at_most_once_per_interval() -> None:
    clock = Clock()
    guard = SpotStorageGuard(30, check_interval_seconds=60, clock=clock)
    session = session_reporting(31.0)

    assert not guard.allows_writes(session)
    clock.now = 59
    assert not guard.allows_writes(session)

    assert session.execute.call_count == 1


def test_resumes_once_below_limit() -> None:
    clock = Clock()
    guard = SpotStorageGuard(30, check_interval_seconds=60, clock=clock)
    session = session_reporting(31.0, 12.0)

    with patch("app.ingestion.storage_guard.logger") as logger:
        assert not guard.allows_writes(session)
        clock.now = 60
        assert guard.allows_writes(session)

    assert not guard.paused
    logger.warning.assert_called_once()
