from app.analytics.aggregation.live import LiveRollups
from app.config import get_settings
from app.infrastructure.database.session import create_session
from app.ingestion.noaa import run_noaa_ingestion
from app.ingestion.persistence import ensure_providers
from app.ingestion.psk_reporter import run_psk_reporter_ingestion
from app.ingestion.scheduler import run_ingestion_schedules
from app.ingestion.storage_guard import SpotStorageGuard
from app.providers.noaa import NOAAProvider
from app.providers.psk_reporter import PSKReporterProvider
from app.sentinel.recorder import SentinelRecorder


async def run_ingestion_runtime(
    live_rollups: LiveRollups | None = None,
    *,
    sentinel_recorder: SentinelRecorder | None = None,
) -> None:
    noaa_provider = NOAAProvider()
    settings = get_settings()
    psk_reporter_provider = PSKReporterProvider(
        host=settings.psk_reporter_mqtt_host,
        port=settings.psk_reporter_mqtt_port,
        topics=settings.psk_reporter_mqtt_topics,
    )
    # One guard for the worker's lifetime, so a reconnect does not reset it.
    storage_guard = SpotStorageGuard(settings.radio_atlas_spot_storage_limit_gb)

    with create_session() as session:
        ensure_providers(session)
        session.commit()

    async def noaa_job() -> int:
        with create_session() as session:
            if sentinel_recorder is not None:
                return await run_noaa_ingestion(
                    session,
                    noaa_provider,
                    sentinel_recorder=sentinel_recorder,
                )
            return await run_noaa_ingestion(
                session,
                noaa_provider,
            )

    async def psk_reporter_job() -> None:
        with create_session() as session:
            if sentinel_recorder is not None:
                await run_psk_reporter_ingestion(
                    session,
                    psk_reporter_provider,
                    storage_guard=storage_guard,
                    live_rollups=live_rollups,
                    sentinel_recorder=sentinel_recorder,
                )
            else:
                await run_psk_reporter_ingestion(
                    session,
                    psk_reporter_provider,
                    storage_guard=storage_guard,
                    live_rollups=live_rollups,
                )

    try:
        await run_ingestion_schedules(
            noaa_job,
            psk_reporter_job,
        )
    finally:
        await noaa_provider.aclose()
