"""Delete replay sessions nobody has used for a while.

A session's ``updated_at`` moves on every control request and on every stream
tick while it plays, so only sessions left idle for the whole TTL are deleted.
A client holding a deleted session gets 404 (or a 1008 stream close) and
creates a new one.
"""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.infrastructure.database.session import create_session
from app.logging.logger import get_logger
from app.replay.session.persistence import delete_replay_sessions_updated_before

logger = get_logger(__name__)

REPLAY_CLEANUP_INTERVAL_SECONDS = 60 * 60


def cleanup_expired_replay_sessions(
    db: Session,
    *,
    now: datetime,
    ttl_seconds: int,
) -> int:
    if ttl_seconds <= 0:
        raise ValueError("replay session TTL must be greater than zero")

    cutoff = now - timedelta(seconds=ttl_seconds)

    return delete_replay_sessions_updated_before(
        db,
        cutoff,
    )


def run_replay_cleanup_job(
    ttl_seconds: int,
    *,
    now: datetime | None = None,
    session_factory: Callable[[], Session] = create_session,
) -> None:
    """One cleanup pass; a failure is logged, never raised."""

    with session_factory() as session:
        try:
            deleted = cleanup_expired_replay_sessions(
                session,
                now=now or datetime.now(UTC),
                ttl_seconds=ttl_seconds,
            )
            session.commit()
        except Exception:
            session.rollback()
            logger.error(
                "Replay session cleanup failed; will retry on next schedule",
                extra={"operation": "replay_cleanup"},
                exc_info=True,
            )
            return

    logger.info(
        "Expired replay sessions deleted",
        extra={"operation": "replay_cleanup", "record_count": deleted},
    )


async def run_replay_cleanup_runtime(
    ttl_seconds: int,
    *,
    interval_seconds: float = REPLAY_CLEANUP_INTERVAL_SECONDS,
) -> None:
    while True:
        # Blocking SQL; keep it off the event loop that serves MQTT intake.
        await asyncio.to_thread(run_replay_cleanup_job, ttl_seconds)
        await asyncio.sleep(interval_seconds)
