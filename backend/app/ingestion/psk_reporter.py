import asyncio
from collections import OrderedDict
from collections.abc import Hashable
from contextlib import suppress
from time import perf_counter

from sqlalchemy.orm import Session

from app.domain import SpotObservation
from app.health import psk_reporter_health
from app.ingestion.persistence import persist_spot_batch
from app.ingestion.storage_guard import SpotStorageGuard
from app.logging.logger import get_logger
from app.observations.deduplication import observation_key
from app.observations.normalizer import normalize_observation
from app.providers.psk_reporter import PSKReporterProvider

logger = get_logger(__name__)

# Recently seen keys kept for deduplication and thinning; the oldest are evicted.
SEEN_KEY_LIMIT = 100_000


def thinning_key(observation: SpotObservation, thin_seconds: int) -> Hashable:
    """One key per propagation path per window.

    FT8 and FT4 stations repeat on a fixed cycle, so the same sender, receiver,
    band and mode is reported many times a minute. Keeping the first report in
    each window keeps every path on the globe and in replay while storing far
    fewer rows. Exact duplicates share the key too, so they are dropped as well.
    """

    window = int(observation.observed_at.timestamp()) // thin_seconds
    return (
        "path",
        observation.provider,
        observation.sender_callsign,
        observation.receiver_callsign,
        observation.band,
        observation.mode,
        window,
    )


async def run_psk_reporter_ingestion(
    session: Session,
    provider: PSKReporterProvider,
    *,
    batch_size: int = 100,
    flush_seconds: float = 1.0,
    thin_seconds: int = 0,
    storage_guard: SpotStorageGuard | None = None,
) -> None:
    if batch_size < 1 or flush_seconds <= 0:
        raise ValueError("Batch size and flush interval must be positive")
    if thin_seconds < 0:
        raise ValueError("Thinning window must not be negative")
    seen: OrderedDict[object, None] = OrderedDict()
    batch: list[SpotObservation] = []
    stream = provider.stream()
    pending = None
    deadline = 0.0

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
        return True

    async def flush() -> None:
        if not batch:
            return
        started = perf_counter()
        # Shield and join the write on cancellation before closing or reusing its session.
        write = asyncio.create_task(asyncio.to_thread(write_batch, list(batch)))
        try:
            stored = await asyncio.shield(write)
        except asyncio.CancelledError:
            await write
            batch.clear()
            raise
        except Exception:
            batch.clear()
            raise
        if not stored:
            batch.clear()
            return
        logger.info(
            "PSK Reporter batch persisted",
            extra={
                "record_count": len(batch),
                "duration_ms": round((perf_counter() - started) * 1000, 2),
            },
        )
        batch.clear()
        psk_reporter_health.record_success()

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
            key = (
                thinning_key(observation, thin_seconds)
                if thin_seconds
                else observation_key(observation)
            )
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
    except (asyncio.CancelledError, Exception):
        await flush()
        raise
    finally:
        if pending is not None:
            pending.cancel()
            with suppress(asyncio.CancelledError, StopAsyncIteration):
                await pending
        await stream.aclose()
