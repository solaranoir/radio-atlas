import asyncio
from collections import OrderedDict
from contextlib import suppress
from datetime import datetime
from time import perf_counter

from sqlalchemy.orm import Session

from app.analytics.aggregation.live import LiveRollups
from app.domain import SpotObservation
from app.health import psk_reporter_health
from app.ingestion.persistence import persist_spot_batch
from app.ingestion.storage_guard import SpotStorageGuard
from app.logging.logger import get_logger
from app.observability.metrics import record_ingestion_batch, set_storage_guard_paused
from app.observability.tracing import start_span
from app.observations.deduplication import observation_key
from app.observations.normalizer import normalize_observation
from app.providers.psk_reporter import PSKReporterProvider
from app.sentinel.mapper import map_psk_commit, map_psk_transport, map_storage_guard
from app.sentinel.recorder import SentinelRecorder

logger = get_logger(__name__)

# Recently seen keys kept for deduplication; the oldest are evicted.
SEEN_KEY_LIMIT = 100_000


async def run_psk_reporter_ingestion(
    session: Session,
    provider: PSKReporterProvider,
    *,
    batch_size: int = 100,
    flush_seconds: float = 1.0,
    storage_guard: SpotStorageGuard | None = None,
    live_rollups: LiveRollups | None = None,
    sentinel_recorder: SentinelRecorder | None = None,
) -> None:
    if batch_size < 1 or flush_seconds <= 0:
        raise ValueError("Batch size and flush interval must be positive")
    seen: OrderedDict[object, None] = OrderedDict()
    batch: list[SpotObservation] = []
    stream = provider.stream()
    pending = None
    deadline = 0.0
    last_observation_at: datetime | None = None

    def write_batch(items: list[SpotObservation]) -> bool:
        """Store the batch; False if the storage guard dropped it instead."""
        try:
            if storage_guard is not None and not storage_guard.allows_writes(session):
                session.rollback()
                return False
            persist_spot_batch(session, items)
            session.commit()
        except Exception:
            session.rollback()
            raise
        # Count only committed spots, so rollups match the raw table (#110).
        if live_rollups is not None:
            live_rollups.add(items)
        return True

    async def flush() -> None:
        if not batch:
            return
        started = perf_counter()
        batch_len = len(batch)
        with start_span(
            "ingestion.psk_reporter.flush",
            tracer_name="radio_atlas.worker",
            attributes={"ingestion.provider": "psk_reporter", "ingestion.batch_size": batch_len},
        ) as span:
            # Shield and join the write on cancellation before closing or reusing its session.
            write = asyncio.create_task(asyncio.to_thread(write_batch, list(batch)))
            try:
                stored = await asyncio.shield(write)
            except asyncio.CancelledError:
                await write
                batch.clear()
                raise
            except Exception as exc:
                elapsed = perf_counter() - started
                batch.clear()
                record_ingestion_batch(
                    provider="psk_reporter",
                    outcome="failed",
                    record_count=batch_len,
                    duration_seconds=elapsed,
                )
                if sentinel_recorder is not None:
                    duration_ms = round(elapsed * 1000, 2)
                    sentinel_recorder.emit(
                        map_psk_commit(
                            committed=False,
                            last_observation_at=last_observation_at,
                            batch_size=batch_len,
                            latency_ms=duration_ms,
                            error=exc,
                        )
                    )
                raise
            elapsed = perf_counter() - started
            duration_ms = round(elapsed * 1000, 2)
            if not stored:
                batch.clear()
                span.set_attribute("ingestion.outcome", "dropped_storage_guard")
                set_storage_guard_paused(True)
                record_ingestion_batch(
                    provider="psk_reporter",
                    outcome="dropped_storage_guard",
                    record_count=batch_len,
                    duration_seconds=elapsed,
                )
                if sentinel_recorder is not None:
                    # Transport stayed healthy while storage guard actively dropped writes.
                    sentinel_recorder.emit(
                        map_psk_transport(
                            connected=True,
                            last_observation_at=last_observation_at,
                        )
                    )
                    sentinel_recorder.emit(
                        map_storage_guard(
                            paused=True,
                            database_gb=storage_guard.last_database_gb if storage_guard else None,
                            limit_gb=storage_guard.limit_gb if storage_guard else None,
                        )
                    )
                return
            span.set_attribute("ingestion.outcome", "persisted")
            set_storage_guard_paused(False)
            record_ingestion_batch(
                provider="psk_reporter",
                outcome="persisted",
                record_count=batch_len,
                duration_seconds=elapsed,
            )
            logger.info(
                "PSK Reporter batch persisted",
                extra={
                    "record_count": batch_len,
                    "duration_ms": duration_ms,
                },
            )
            batch.clear()
            psk_reporter_health.record_success()
            if sentinel_recorder is not None:
                sentinel_recorder.emit(
                    map_psk_transport(
                        connected=True,
                        last_observation_at=last_observation_at,
                    )
                )
                sentinel_recorder.emit(
                    map_psk_commit(
                        committed=True,
                        last_observation_at=last_observation_at,
                        batch_size=batch_len,
                        latency_ms=duration_ms,
                    )
                )
                if storage_guard is not None:
                    sentinel_recorder.emit(
                        map_storage_guard(
                            paused=False,
                            database_gb=storage_guard.last_database_gb,
                            limit_gb=storage_guard.limit_gb,
                        )
                    )

    try:
        while True:
            if pending is None:
                pending = asyncio.create_task(anext(stream))
            timeout = max(0, deadline - asyncio.get_running_loop().time()) if batch else None
            done, _ = await asyncio.wait({pending}, timeout=timeout)
            if not done:
                await flush()
                continue
            try:
                raw = pending.result()
            except StopAsyncIteration:
                pending = None
                break
            pending = None
            observation = normalize_observation(raw)
            if not isinstance(observation, SpotObservation):
                raise TypeError("PSK Reporter must emit spot observations")
            if last_observation_at is None or observation.observed_at > last_observation_at:
                last_observation_at = observation.observed_at
            key = observation_key(observation)
            if key in seen:
                continue
            seen[key] = None
            if len(seen) > SEEN_KEY_LIMIT:
                seen.popitem(last=False)
            if not batch:
                deadline = asyncio.get_running_loop().time() + flush_seconds
            batch.append(observation)
            if len(batch) >= batch_size:
                await flush()
        await flush()
    except asyncio.CancelledError:
        await flush()
        raise
    except Exception as exc:
        if sentinel_recorder is not None:
            sentinel_recorder.emit(
                map_psk_transport(
                    connected=False,
                    last_observation_at=last_observation_at,
                    error=exc,
                )
            )
        await flush()
        raise
    finally:
        if pending is not None:
            pending.cancel()
            with suppress(asyncio.CancelledError, StopAsyncIteration):
                await pending
        await stream.aclose()
