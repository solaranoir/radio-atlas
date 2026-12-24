from time import perf_counter

from sqlalchemy.orm import Session

from app.domain import SolarObservation
from app.ingestion.persistence import persist_observation
from app.observability.metrics import record_ingestion_batch
from app.observability.tracing import start_span
from app.observations.deduplication import ObservationDeduplicator
from app.observations.normalizer import normalize_observation
from app.providers.noaa import NOAAProvider
from app.sentinel.mapper import map_noaa_failure, map_noaa_observations
from app.sentinel.recorder import SentinelRecorder


async def run_noaa_ingestion(
    session: Session,
    provider: NOAAProvider,
    *,
    sentinel_recorder: SentinelRecorder | None = None,
) -> int:
    deduplicator = ObservationDeduplicator()
    started = perf_counter()

    with start_span(
        "ingestion.noaa",
        tracer_name="radio_atlas.worker",
        attributes={"ingestion.provider": "noaa"},
    ) as span:
        try:
            observations = await provider.fetch()

            persisted = 0
            solar_observations: list[SolarObservation] = []

            for observation in observations:
                normalized = normalize_observation(observation)
                if isinstance(normalized, SolarObservation):
                    solar_observations.append(normalized)

                if deduplicator.is_duplicate(normalized):
                    continue

                persist_observation(
                    session,
                    normalized,
                )
                persisted += 1

            session.commit()
        except Exception as exc:
            elapsed = perf_counter() - started
            record_ingestion_batch(
                provider="noaa",
                outcome="failed",
                record_count=0,
                duration_seconds=elapsed,
            )
            if sentinel_recorder is not None:
                latency_ms = round(elapsed * 1000.0, 2)
                for health in map_noaa_failure(error=exc, latency_ms=latency_ms):
                    sentinel_recorder.emit(health)
            raise

        elapsed = perf_counter() - started
        span.set_attribute("ingestion.persisted_count", persisted)
        record_ingestion_batch(
            provider="noaa",
            outcome="persisted",
            record_count=persisted,
            duration_seconds=elapsed,
        )
        if sentinel_recorder is not None:
            latency_ms = round(elapsed * 1000.0, 2)
            for health in map_noaa_observations(solar_observations, latency_ms=latency_ms):
                sentinel_recorder.emit(health)

        return persisted
