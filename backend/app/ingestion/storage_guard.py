"""Stop storing raw spots before the database disk fills.

Render suspends a database whose disk is full, which takes down ingestion,
aggregation and API deploys together (November 2026). The guard checks the
database size at most once per interval and, while it is at or above the
limit, tells ingestion to drop spots instead of storing them. Rollups and
retention keep running.

``pg_database_size`` counts table files, and DELETE does not shrink them, so
the size stays at its peak after retention deletes spots: once the guard
trips it stays tripped until an operator frees space (see Render.md). Set the
limit above the expected steady-state size so it only trips on runaway growth.
"""

import time
from collections.abc import Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.logging.logger import get_logger

logger = get_logger(__name__)

DEFAULT_CHECK_INTERVAL_SECONDS = 60.0
BYTES_PER_GB = 1024**3


class SpotStorageGuard:
    def __init__(
        self,
        limit_gb: float,
        *,
        check_interval_seconds: float = DEFAULT_CHECK_INTERVAL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit_bytes = int(limit_gb * BYTES_PER_GB)
        self._check_interval_seconds = check_interval_seconds
        self._clock = clock
        self._checked_at: float | None = None
        self._paused = False
        self._last_size_bytes: int | None = None

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def limit_gb(self) -> float:
        return round(self._limit_bytes / BYTES_PER_GB, 2)

    @property
    def last_database_gb(self) -> float | None:
        if self._last_size_bytes is None:
            return None
        return round(self._last_size_bytes / BYTES_PER_GB, 2)

    def allows_writes(self, session: Session) -> bool:
        if self._limit_bytes <= 0:
            return True
        now = self._clock()
        if self._checked_at is None or now - self._checked_at >= self._check_interval_seconds:
            self._checked_at = now
            self._update(self._database_size(session))
        return not self._paused

    def _update(self, size: int) -> None:
        self._last_size_bytes = size
        paused = size >= self._limit_bytes
        extra = {
            "operation": "storage_guard",
            "database_gb": round(size / BYTES_PER_GB, 2),
            "limit_gb": round(self._limit_bytes / BYTES_PER_GB, 2),
        }
        if paused and not self._paused:
            logger.error("Database at storage limit; spot storage paused", extra=extra)
        elif self._paused and not paused:
            logger.warning("Database below storage limit; spot storage resumed", extra=extra)
        self._paused = paused

    @staticmethod
    def _database_size(session: Session) -> int:
        size = session.execute(text("SELECT pg_database_size(current_database())")).scalar_one()
        return int(size)
