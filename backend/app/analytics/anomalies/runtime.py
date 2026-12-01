from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.analytics.aggregation.jobs import floor_to_day, floor_to_hour
from app.analytics.anomalies.config import (
    DEFAULT_BASELINE_CONFIG,
    DEFAULT_SCORING_CONFIG,
    BaselineConfig,
    ScoringConfig,
)
from app.analytics.anomalies.detection import refresh_anomalies
from app.analytics.anomalies.models import Resolution
from app.analytics.anomalies.service import refresh_baselines
from app.infrastructure.database.session import create_session
from app.logging.logger import get_logger

logger = get_logger(__name__)


def run_baseline_refresh(
    *,
    now: datetime | None = None,
    config: BaselineConfig = DEFAULT_BASELINE_CONFIG,
    session_factory: Callable[[], Session] = create_session,
) -> None:
    """Refresh stored baselines as of the start of the current UTC day.

    Runs after the daily rollup refresh so yesterday's daily rollups exist.
    A failure is logged, never raised: baselines are derived data and the
    next daily run rebuilds them from scratch.
    """

    as_of = floor_to_day(now or datetime.now(UTC))
    with session_factory() as session:
        try:
            result = refresh_baselines(session, as_of=as_of, config=config)
            session.commit()
        except Exception:
            session.rollback()
            logger.error(
                "Baseline refresh failed; will retry on next schedule",
                extra={"operation": "baselines", "as_of": as_of.isoformat()},
                exc_info=True,
            )
            return

    logger.info(
        "Baselines refreshed",
        extra={
            "operation": "baselines",
            "baseline_version": result.baseline_version,
            "as_of": as_of.isoformat(),
            "snapshots": result.snapshot_count,
            "band_dimensions": result.band_dimensions,
            "station_dimensions": result.station_dimensions,
            "pruned_rows": result.pruned_rows,
            **{f"quality_{k}": v for k, v in result.quality_totals().items()},
        },
    )


# Rescore a few recent hours so late-arriving spots and the hourly rollup
# lookback (2 hours) are reflected; rescoring replaces, never duplicates.
HOURLY_SCORING_LOOKBACK = timedelta(hours=3)


def run_anomaly_scoring(
    resolution: Resolution,
    *,
    now: datetime | None = None,
    config: ScoringConfig = DEFAULT_SCORING_CONFIG,
    session_factory: Callable[[], Session] = create_session,
) -> None:
    """Score recently completed buckets against stored baselines.

    hour: the last three completed hours. day: yesterday. A failure is logged,
    never raised; the next run rescores the same window.
    """

    current = now or datetime.now(UTC)
    if resolution == "hour":
        end = floor_to_hour(current)
        start = end - HOURLY_SCORING_LOOKBACK
    else:
        end = floor_to_day(current)
        start = end - timedelta(days=1)

    with session_factory() as session:
        try:
            result = refresh_anomalies(
                session, resolution=resolution, start=start, end=end, config=config
            )
            session.commit()
        except Exception:
            session.rollback()
            logger.error(
                "Anomaly scoring failed; will retry on next schedule",
                extra={"operation": "anomalies", "resolution": resolution},
                exc_info=True,
            )
            return

    log = logger.warning if result.missing_baselines else logger.info
    log(
        "Anomalies scored"
        + (" (no stored baselines for some buckets)" if result.missing_baselines else ""),
        extra={
            "operation": "anomalies",
            "detector_version": config.version,
            "resolution": resolution,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "scored_buckets": result.scored_buckets,
            "candidates": len(result.candidates),
            "persisted": result.persisted,
            "replaced": result.replaced,
        },
    )
