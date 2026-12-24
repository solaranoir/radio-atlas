"""Unit tests for BoundedSentinelRecorder backpressure and fault isolation (ATLAS-102)."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from sentinel import Availability, Freshness, InstrumentHealth, Integrity, PipelineStage

from app.sentinel.recorder import BoundedSentinelRecorder, NullSentinelRecorder
from app.sentinel.repository import RecordHealthOutcome, SentinelHealthRepository

NOW = datetime(2026, 12, 23, 18, 0, 0, tzinfo=UTC)


def _health(offset_seconds: int = 0) -> InstrumentHealth:
    return InstrumentHealth(
        instrument_id="noaa:solar_wind",
        source="noaa_swpc",
        stage=PipelineStage.COMMIT,
        checked_at=NOW + timedelta(seconds=offset_seconds),
        availability=Availability.REACHABLE,
        freshness=Freshness.CURRENT,
        integrity=Integrity.VALID,
    )


def test_null_recorder_is_noop() -> None:
    recorder = NullSentinelRecorder()
    assert recorder.emit(_health()) is False


def test_bounded_recorder_rejects_non_positive_maxsize() -> None:
    with pytest.raises(ValueError, match="maxsize"):
        BoundedSentinelRecorder(lambda: MagicMock(), maxsize=0)


async def test_bounded_recorder_drops_when_queue_full_and_persists_queued() -> None:
    committed = 0

    class FakeSession:
        def commit(self) -> None:
            nonlocal committed
            committed += 1

        def rollback(self) -> None:
            raise AssertionError("rollback should not be called on success")

    @contextmanager
    def fake_session_factory() -> Iterator[FakeSession]:
        yield FakeSession()

    class FakeRepo(SentinelHealthRepository):
        def __init__(self) -> None:
            self.recorded: list[tuple[InstrumentHealth, str | None]] = []

        def record_health(
            self,
            session: object,
            health: InstrumentHealth,
            *,
            display_name: str | None = None,
            event_key: str | None = None,
        ) -> RecordHealthOutcome:
            del session, event_key
            self.recorded.append((health, display_name))
            return RecordHealthOutcome(
                current_updated=True,
                event_recorded=True,
                event_coalesced=False,
                duplicate_event=False,
                event_key="k",
            )

    repo = FakeRepo()
    recorder = BoundedSentinelRecorder(
        fake_session_factory,  # type: ignore[arg-type]
        repository=repo,
        maxsize=2,
    )

    assert recorder.emit(_health(0)) is True
    assert recorder.emit(_health(1)) is True
    # Third emit hits backpressure ceiling and drops without raising or blocking
    assert recorder.emit(_health(2)) is False
    assert recorder.metrics.enqueued == 2
    assert recorder.metrics.dropped_queue_full == 1
    assert recorder.queue_depth == 2

    processed = await recorder.flush_pending()
    assert processed == 2
    assert committed == 2
    assert recorder.metrics.persisted == 2
    assert recorder.metrics.write_failures == 0
    assert len(repo.recorded) == 2
    assert repo.recorded[0][1] == "NOAA SWPC Solar Wind"


async def test_bounded_recorder_isolates_db_write_failure_and_rolls_back() -> None:
    rollbacks = 0

    class FailingSession:
        def commit(self) -> None:
            raise RuntimeError("disk full")

        def rollback(self) -> None:
            nonlocal rollbacks
            rollbacks += 1

    @contextmanager
    def failing_session_factory() -> Iterator[FailingSession]:
        yield FailingSession()

    class StubRepo(SentinelHealthRepository):
        def record_health(
            self,
            session: object,
            health: InstrumentHealth,
            *,
            display_name: str | None = None,
            event_key: str | None = None,
        ) -> RecordHealthOutcome:
            del session, health, display_name, event_key
            return RecordHealthOutcome(
                current_updated=True,
                event_recorded=False,
                event_coalesced=False,
                duplicate_event=False,
                event_key="k",
            )

    recorder = BoundedSentinelRecorder(
        failing_session_factory,  # type: ignore[arg-type]
        repository=StubRepo(),
        maxsize=4,
    )
    assert recorder.emit(_health(0)) is True

    # Must NOT raise; rolls back and increments write_failures without counting persisted.
    ok = await recorder.process_one()
    assert ok is False
    assert rollbacks == 1
    assert recorder.metrics.persisted == 0
    assert recorder.metrics.write_failures == 1
