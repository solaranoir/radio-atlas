import asyncio
from datetime import UTC, datetime
from unittest.mock import MagicMock, Mock, patch

import pytest
from sqlalchemy.orm import Session

from app.replay.session.expiry import (
    cleanup_expired_replay_sessions,
    run_replay_cleanup_job,
    run_replay_cleanup_runtime,
)


def test_cleanup_uses_ttl_to_calculate_cutoff() -> None:
    db = Mock(spec=Session)
    now = datetime(2026, 9, 29, 12, 0, tzinfo=UTC)

    with pytest.MonkeyPatch.context() as monkeypatch:
        delete_mock = Mock(return_value=3)
        monkeypatch.setattr(
            "app.replay.session.expiry.delete_replay_sessions_updated_before",
            delete_mock,
        )

        deleted_count = cleanup_expired_replay_sessions(
            db,
            now=now,
            ttl_seconds=3600,
        )

    cutoff = datetime(2026, 9, 29, 11, 0, tzinfo=UTC)

    delete_mock.assert_called_once_with(db, cutoff)
    assert deleted_count == 3


@pytest.mark.parametrize("ttl_seconds", [0, -1])
def test_cleanup_rejects_non_positive_ttl(ttl_seconds: int) -> None:
    db = Mock(spec=Session)
    now = datetime(2026, 9, 29, 12, 0, tzinfo=UTC)

    with pytest.raises(
        ValueError,
        match="replay session TTL must be greater than zero",
    ):
        cleanup_expired_replay_sessions(
            db,
            now=now,
            ttl_seconds=ttl_seconds,
        )


def _session_factory(session: Mock) -> MagicMock:
    factory = MagicMock()
    factory.return_value.__enter__.return_value = session
    return factory


def test_cleanup_job_deletes_and_commits() -> None:
    session = Mock(spec=Session)
    now = datetime(2026, 9, 29, 12, 0, tzinfo=UTC)

    with patch(
        "app.replay.session.expiry.delete_replay_sessions_updated_before",
        return_value=2,
    ) as delete_mock:
        run_replay_cleanup_job(3600, now=now, session_factory=_session_factory(session))

    delete_mock.assert_called_once_with(session, datetime(2026, 9, 29, 11, 0, tzinfo=UTC))
    session.commit.assert_called_once()
    session.rollback.assert_not_called()


def test_cleanup_job_rolls_back_and_does_not_raise_on_failure() -> None:
    session = Mock(spec=Session)

    with patch(
        "app.replay.session.expiry.delete_replay_sessions_updated_before",
        side_effect=RuntimeError("database unavailable"),
    ):
        run_replay_cleanup_job(3600, session_factory=_session_factory(session))

    session.rollback.assert_called_once()
    session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_cleanup_runtime_runs_at_start_and_then_on_the_interval() -> None:
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise asyncio.CancelledError

    with (
        patch("app.replay.session.expiry.run_replay_cleanup_job") as job,
        patch("app.replay.session.expiry.asyncio.sleep", side_effect=fake_sleep),
        pytest.raises(asyncio.CancelledError),
    ):
        await run_replay_cleanup_runtime(7200, interval_seconds=60)

    assert job.call_count == 2
    job.assert_called_with(7200)
    assert sleeps == [60, 60]
