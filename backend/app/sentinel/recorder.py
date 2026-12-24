"""Bounded-queue Sentinel telemetry recorder with backpressure and fault isolation.

Sentinel telemetry writes MUST NEVER block or fail core radio/solar ingestion.
When the queue is saturated or the database is unavailable, excess snapshots are
dropped/counted and telemetry write failures are logged without reporting a
healthy commit.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from sentinel import InstrumentHealth
from sqlalchemy.orm import Session

from app.logging.logger import get_logger
from app.sentinel.mapper import INSTRUMENT_DISPLAY_NAMES
from app.sentinel.repository import RecordHealthOutcome, SentinelHealthRepository

logger = get_logger(__name__)

SessionFactory = Callable[[], AbstractContextManager[Session]]

DEFAULT_SENTINEL_QUEUE_MAXSIZE = 256


@dataclass
class RecorderMetrics:
    """In-memory diagnostic counters for Sentinel telemetry recording."""

    enqueued: int = 0
    persisted: int = 0
    dropped_queue_full: int = 0
    write_failures: int = 0
    duplicates: int = 0
    coalesced: int = 0


class SentinelRecorder(Protocol):
    """Non-blocking interface used by ingestion and rollup stages to emit health."""

    def emit(
        self,
        health: InstrumentHealth,
        *,
        display_name: str | None = None,
    ) -> bool: ...


class NullSentinelRecorder:
    """No-op recorder used when ``RADIO_ATLAS_SENTINEL_COLLECTION_ENABLED`` is False."""

    def emit(
        self,
        health: InstrumentHealth,
        *,
        display_name: str | None = None,
    ) -> bool:
        del health, display_name
        return False


class BoundedSentinelRecorder:
    """Async bounded-queue recorder isolating Sentinel DB persistence from ingestion."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        repository: SentinelHealthRepository | None = None,
        maxsize: int = DEFAULT_SENTINEL_QUEUE_MAXSIZE,
    ) -> None:
        if maxsize < 1:
            raise ValueError("maxsize must be >= 1")
        self._session_factory = session_factory
        self._repository = repository or SentinelHealthRepository()
        self._queue: asyncio.Queue[tuple[InstrumentHealth, str | None]] = asyncio.Queue(
            maxsize=maxsize
        )
        self.metrics = RecorderMetrics()

    @property
    def queue_depth(self) -> int:
        return self._queue.qsize()

    @property
    def maxsize(self) -> int:
        return self._queue.maxsize

    def emit(
        self,
        health: InstrumentHealth,
        *,
        display_name: str | None = None,
    ) -> bool:
        """Enqueue a health snapshot without blocking; drop on backpressure."""
        resolved_name = display_name or INSTRUMENT_DISPLAY_NAMES.get(health.instrument_id)
        try:
            self._queue.put_nowait((health, resolved_name))
        except asyncio.QueueFull:
            self.metrics.dropped_queue_full += 1
            logger.warning(
                "Sentinel telemetry queue full; dropping health snapshot",
                extra={
                    "operation": "sentinel_telemetry_backpressure",
                    "instrument_id": health.instrument_id,
                    "stage": str(health.stage),
                    "dropped_total": self.metrics.dropped_queue_full,
                    "queue_maxsize": self._queue.maxsize,
                },
            )
            return False
        self.metrics.enqueued += 1
        return True

    def _persist_sync(
        self,
        health: InstrumentHealth,
        display_name: str | None,
    ) -> RecordHealthOutcome:
        with self._session_factory() as session:
            try:
                outcome = self._repository.record_health(
                    session,
                    health,
                    display_name=display_name,
                )
                session.commit()
                return outcome
            except Exception:
                session.rollback()
                raise

    async def process_one(self) -> bool:
        """Pop and persist one queued snapshot; never raises for persistence errors."""
        health, display_name = await self._queue.get()
        try:
            outcome = await asyncio.to_thread(self._persist_sync, health, display_name)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.metrics.write_failures += 1
            logger.error(
                "Failed to persist Sentinel health snapshot",
                extra={
                    "operation": "sentinel_telemetry_write",
                    "instrument_id": health.instrument_id,
                    "stage": str(health.stage),
                    "error": str(exc),
                    "write_failures_total": self.metrics.write_failures,
                },
            )
            return False
        else:
            self.metrics.persisted += 1
            if outcome.duplicate_event:
                self.metrics.duplicates += 1
            if outcome.event_coalesced:
                self.metrics.coalesced += 1
            return True
        finally:
            self._queue.task_done()

    async def flush_pending(self) -> int:
        """Drain all currently queued items without waiting for future items."""
        processed = 0
        while not self._queue.empty():
            await self.process_one()
            processed += 1
        return processed

    async def run(self) -> None:
        """Background worker loop persisting queued Sentinel snapshots until cancelled."""
        while True:
            await self.process_one()
