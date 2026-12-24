"""Dedicated Render worker; API replicas never own production ingestion."""

import asyncio
import signal
from datetime import UTC, datetime

from prometheus_client import start_http_server

from app.analytics.aggregation.live import LiveRollups
from app.analytics.aggregation.runtime import run_aggregation_runtime
from app.config import get_settings
from app.infrastructure.database.session import create_session
from app.ingestion.retention import run_retention_runtime
from app.ingestion.runtime import run_ingestion_runtime
from app.logging.logger import configure_logging, get_logger
from app.observability.metrics import METRICS_REGISTRY
from app.observability.tracing import configure_tracing
from app.replay.session.expiry import run_replay_cleanup_runtime
from app.sentinel.recorder import BoundedSentinelRecorder

logger = get_logger(__name__)


def _maybe_start_worker_metrics_server(port: object) -> None:
    if not isinstance(port, int) or isinstance(port, bool) or port <= 0:
        return
    try:
        start_http_server(port, registry=METRICS_REGISTRY)
        logger.info(
            "Worker Prometheus metrics server started",
            extra={"operation": "observability", "port": port},
        )
    except OSError:
        logger.warning(
            "Worker Prometheus metrics server could not bind; continuing without it",
            extra={"operation": "observability", "port": port},
            exc_info=True,
        )


async def run_worker() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for name in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(name, stop.set)
    try:
        async with asyncio.TaskGroup() as tasks:
            settings = get_settings()
            _maybe_start_worker_metrics_server(settings.radio_atlas_worker_metrics_port)
            # Created before ingestion starts: hours beginning after this are
            # counted in full and need no raw-spot rollup (#110).
            live_rollups = (
                LiveRollups(started_at=datetime.now(UTC))
                if settings.radio_atlas_live_rollups_enabled
                else None
            )
            # Feature-flagged Sentinel telemetry recorder (P2 ATLAS-101); default off.
            sentinel_recorder = (
                BoundedSentinelRecorder(create_session)
                if settings.radio_atlas_sentinel_collection_enabled is True
                else None
            )
            # Rollups and retention take turns: never two heavy scans at once.
            heavy_jobs = asyncio.Lock()
            if sentinel_recorder is not None:
                ingestion_task = tasks.create_task(
                    run_ingestion_runtime(live_rollups, sentinel_recorder=sentinel_recorder)
                )
                aggregation_task = tasks.create_task(
                    run_aggregation_runtime(
                        live_rollups,
                        heavy_jobs=heavy_jobs,
                        sentinel_recorder=sentinel_recorder,
                    )
                )
                workers = [
                    ingestion_task,
                    aggregation_task,
                    tasks.create_task(sentinel_recorder.run()),
                    tasks.create_task(
                        run_replay_cleanup_runtime(settings.radio_atlas_replay_session_ttl_seconds)
                    ),
                ]
            else:
                workers = [
                    tasks.create_task(run_ingestion_runtime(live_rollups)),
                    tasks.create_task(run_aggregation_runtime(live_rollups, heavy_jobs=heavy_jobs)),
                    tasks.create_task(
                        run_replay_cleanup_runtime(settings.radio_atlas_replay_session_ttl_seconds)
                    ),
                ]
            retention_days = settings.radio_atlas_spot_retention_days
            if retention_days > 0:
                workers.append(
                    tasks.create_task(run_retention_runtime(retention_days, heavy_jobs=heavy_jobs))
                )
            await stop.wait()
            for worker in workers:
                worker.cancel()
    finally:
        for name in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(name)


def configure_worker_logging() -> None:
    """Configure standardized JSON logging and tracing for the ingestion worker."""

    settings = get_settings()
    service_name = settings.radio_atlas_service_name or "radio-atlas-ingestion"
    configure_logging(
        level=settings.radio_atlas_log_level,
        service=service_name,
        env=settings.radio_atlas_env,
    )
    configure_tracing(
        service=service_name,
        env=settings.radio_atlas_env,
        enabled=settings.radio_atlas_tracing_enabled,
        otlp_endpoint=settings.otel_exporter_otlp_endpoint or None,
        sample_rate=settings.radio_atlas_tracing_sample_rate,
    )


if __name__ == "__main__":
    configure_worker_logging()
    asyncio.run(run_worker())
