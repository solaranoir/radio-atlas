from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.analytics.aggregation.jobs import floor_to_day, floor_to_hour
from app.analytics.aggregation.scheduler import (
    DAILY_AGGREGATION_INTERVAL_SECONDS,
    HOURLY_AGGREGATION_INTERVAL_SECONDS,
)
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
from app.logging.jobs import job_run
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
            with job_run(
                logger,
                "anomalies.baselines",
                operation="anomalies",
                retry_in_seconds=DAILY_AGGREGATION_INTERVAL_SECONDS,
                as_of=as_of.isoformat(),
            ) as run:
                result = refresh_baselines(session, as_of=as_of, config=config)
                run.record(
                    baseline_version=result.baseline_version,
                    snapshots=result.snapshot_count,
                    band_dimensions=result.band_dimensions,
                    station_dimensions=result.station_dimensions,
                    pruned_rows=result.pruned_rows,
                    **{f"quality_{k}": v for k, v in result.quality_totals().items()},
                )
                session.commit()
        except Exception:
            # job_run has logged the failure.
            session.rollback()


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

    interval = (
        HOURLY_AGGREGATION_INTERVAL_SECONDS
        if resolution == "hour"
        else DAILY_AGGREGATION_INTERVAL_SECONDS
    )
    with session_factory() as session:
        try:
            with job_run(
                logger,
                f"anomalies.scoring.{resolution}",
                operation="anomalies",
                retry_in_seconds=interval,
                detector_version=config.version,
                resolution=resolution,
                start=start.isoformat(),
                end=end.isoformat(),
            ) as run:
                result = refresh_anomalies(
                    session, resolution=resolution, start=start, end=end, config=config
                )
                run.record(
                    scored_buckets=result.scored_buckets,
                    candidates=len(result.candidates),
                    persisted=result.persisted,
                    replaced=result.replaced,
                )
                if result.missing_baselines:
                    run.warn("no stored baselines for some buckets")
                session.commit()
        except Exception:
            # job_run has logged the failure.
            session.rollback()
