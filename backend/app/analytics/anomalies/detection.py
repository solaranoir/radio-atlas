"""Anomaly detection over a time window: load inputs, score, store.

``score_window`` is read-only. With ``baseline_source="computed"`` it derives
point-in-time baselines (as of each bucket's UTC day) from rollups, which makes
historical backfills reproducible. With ``"stored"`` it uses the newest stored
snapshot set, which is what the worker does every hour.

Only buckets in which ingestion was running are scored for radio anomalies,
so an outage never produces "band went quiet" events. Solar (Kp) events are
scored for every bucket because they do not depend on PSK ingestion.
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.analytics.aggregation.jobs import floor_to_day, floor_to_hour
from app.analytics.anomalies.baseline import model_value, slot_of
from app.analytics.anomalies.config import DEFAULT_SCORING_CONFIG, MetricSpec, ScoringConfig
from app.analytics.anomalies.models import (
    AnomalyCandidate,
    BaselineSnapshot,
    DimensionKey,
    Resolution,
)
from app.analytics.anomalies.persistence import replace_anomalies
from app.analytics.anomalies.queries import (
    load_active_buckets,
    load_band_rollups,
    load_kp_readings,
    load_station_rollups,
    load_stored_baselines,
)
from app.analytics.anomalies.scoring import (
    meets_persist_threshold,
    score_dimension,
    score_solar,
    solar_context,
)
from app.analytics.anomalies.service import compute_baselines

BaselineSource = Literal["stored", "computed"]
# (dimension, slot) -> metric -> snapshot, for one resolution.
SnapshotIndex = dict[tuple[DimensionKey, int], dict[str, BaselineSnapshot]]
RowIndex = dict[DimensionKey, dict[datetime, dict[str, Any]]]

STEP: dict[str, timedelta] = {"hour": timedelta(hours=1), "day": timedelta(days=1)}


@dataclass(frozen=True)
class DetectionResult:
    resolution: Resolution
    start: datetime
    end: datetime
    scored_buckets: int
    # Active buckets that had baselines, i.e. were actually scored for radio events.
    radio_buckets: tuple[datetime, ...]
    candidates: tuple[AnomalyCandidate, ...]
    persisted: int = 0
    replaced: int = 0
    missing_baselines: bool = False


def score_window(
    session: Session,
    *,
    resolution: Resolution,
    start: datetime,
    end: datetime,
    config: ScoringConfig = DEFAULT_SCORING_CONFIG,
    baseline_source: BaselineSource = "stored",
) -> DetectionResult:
    """Score every bucket in [start, end); returns all candidates, unfiltered."""

    active = load_active_buckets(session, resolution=resolution, start=start, end=end)
    indexes = _baseline_indexes(session, active, resolution, config, baseline_source)

    stations = sorted(
        {dim for index in indexes.values() for dim, _ in index if dim.dimension_type == "station"}
    )
    rows = _index_rows(load_band_rollups(session, resolution=resolution, start=start, end=end))
    rows.update(
        _index_rows(
            load_station_rollups(
                session, resolution=resolution, start=start, end=end, stations=stations
            )
        )
    )
    kp = _kp_by_bucket(load_kp_readings(session, start=start, end=end), resolution)
    specs = _specs(config)

    candidates: list[AnomalyCandidate] = []
    radio_buckets: list[datetime] = []
    for bucket in active:
        index = indexes.get(floor_to_day(bucket), {})
        if not index:
            continue
        radio_buckets.append(bucket)
        candidates.extend(
            _score_bucket(bucket, resolution, index, rows, specs, kp.get(bucket), config)
        )
    for bucket in _buckets(start, end, resolution):
        solar = score_solar(
            resolution=resolution,
            bucket_start=bucket,
            bucket_end=bucket + STEP[resolution],
            kp_max=kp.get(bucket),
            config=config,
        )
        if solar is not None:
            candidates.append(solar)

    candidates.sort(key=lambda c: (c.bucket_start, c.dimension))
    return DetectionResult(
        resolution=resolution,
        start=start,
        end=end,
        scored_buckets=len(radio_buckets),
        radio_buckets=tuple(radio_buckets),
        candidates=tuple(candidates),
        missing_baselines=len(radio_buckets) < len(active),
    )


def refresh_anomalies(
    session: Session,
    *,
    resolution: Resolution,
    start: datetime,
    end: datetime,
    config: ScoringConfig = DEFAULT_SCORING_CONFIG,
    baseline_source: BaselineSource = "stored",
) -> DetectionResult:
    """Score the window and replace its stored events. The caller commits."""

    result = score_window(
        session,
        resolution=resolution,
        start=start,
        end=end,
        config=config,
        baseline_source=baseline_source,
    )
    kept = [c for c in result.candidates if meets_persist_threshold(c, config)]
    replaced = replace_anomalies(
        session,
        detector_version=config.version,
        resolution=resolution,
        start=start,
        end=end,
        radio_buckets=result.radio_buckets,
        candidates=kept,
    )
    return DetectionResult(
        resolution=result.resolution,
        start=start,
        end=end,
        scored_buckets=result.scored_buckets,
        radio_buckets=result.radio_buckets,
        candidates=result.candidates,
        persisted=len(kept),
        replaced=replaced,
        missing_baselines=result.missing_baselines,
    )


def _score_bucket(
    bucket: datetime,
    resolution: Resolution,
    index: SnapshotIndex,
    rows: RowIndex,
    specs: dict[str, dict[str, MetricSpec]],
    kp_max: float | None,
    config: ScoringConfig,
) -> Iterator[AnomalyCandidate]:
    slot = slot_of(bucket, resolution)
    dimensions = sorted(dim for dim, dim_slot in index if dim_slot == slot)
    ratio = _ingestion_ratio(bucket, slot, dimensions, index, rows)
    solar = solar_context(kp_max, config)

    for dimension in dimensions:
        dimension_specs = specs[dimension.dimension_type]
        row = rows.get(dimension, {}).get(bucket)
        candidate = score_dimension(
            dimension=dimension,
            resolution=resolution,
            bucket_start=bucket,
            bucket_end=bucket + STEP[resolution],
            actuals={name: model_value(row, spec) for name, spec in dimension_specs.items()},
            snapshots=index[(dimension, slot)],
            specs=dimension_specs,
            config=config,
            solar=solar,
            ingestion_ratio=ratio,
        )
        if candidate is not None:
            yield candidate


def _ingestion_ratio(
    bucket: datetime,
    slot: int,
    dimensions: Sequence[DimensionKey],
    index: SnapshotIndex,
    rows: RowIndex,
) -> float | None:
    """Total band observations in the bucket relative to the baselines' expectation."""

    expected = 0.0
    actual = 0.0
    for dimension in dimensions:
        if dimension.dimension_type != "band":
            continue
        snapshot = index[(dimension, slot)].get("observation_count")
        if snapshot is not None and snapshot.expected_value is not None:
            expected += snapshot.expected_value
        row = rows.get(dimension, {}).get(bucket)
        actual += float(row["observation_count"]) if row else 0.0
    return actual / expected if expected > 0 else None


def _baseline_indexes(
    session: Session,
    active: Sequence[datetime],
    resolution: Resolution,
    config: ScoringConfig,
    source: BaselineSource,
) -> dict[datetime, SnapshotIndex]:
    indexes: dict[datetime, SnapshotIndex] = {}
    for day in sorted({floor_to_day(bucket) for bucket in active}):
        if source == "computed":
            snapshots = compute_baselines(session, as_of=day, config=config.baseline)
        else:
            snapshots = load_stored_baselines(
                session, baseline_version=config.baseline.version, at_or_before=day
            )
        indexes[day] = snapshot_index(snapshots, resolution)
    return indexes


def snapshot_index(snapshots: Iterable[BaselineSnapshot], resolution: Resolution) -> SnapshotIndex:
    index: SnapshotIndex = defaultdict(dict)
    for snapshot in snapshots:
        if snapshot.resolution == resolution:
            index[(snapshot.dimension, snapshot.slot)][snapshot.metric] = snapshot
    return dict(index)


def _index_rows(grouped: dict[DimensionKey, list[dict[str, Any]]]) -> RowIndex:
    return {dim: {row["bucket_start"]: row for row in rows} for dim, rows in grouped.items()}


def _kp_by_bucket(
    readings: Sequence[tuple[datetime, float]], resolution: Resolution
) -> dict[datetime, float]:
    """Highest Kp reading inside each bucket (NOAA's 1-minute Kp feed)."""

    peak: dict[datetime, float] = {}
    for observed_at, value in readings:
        bucket = floor_to_hour(observed_at) if resolution == "hour" else floor_to_day(observed_at)
        peak[bucket] = max(value, peak.get(bucket, value))
    return peak


def _specs(config: ScoringConfig) -> dict[str, dict[str, MetricSpec]]:
    baseline = config.baseline
    return {
        dimension_type: {
            spec.name: spec
            for spec in baseline.metrics_for(dimension_type)
            if spec.name in config.weights_for(dimension_type)
        }
        for dimension_type in ("band", "station")
    }


def _buckets(start: datetime, end: datetime, resolution: Resolution) -> Iterator[datetime]:
    current = start
    while current < end:
        yield current
        current += STEP[resolution]
