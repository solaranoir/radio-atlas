"""Evaluate the production detector against known events (Story 5.5).

The Story 5.1 harness compares candidate *methods* on one metric at an equal
alert budget. This module tests what actually ships: Story 5.2 baselines and
Story 5.3 composite scoring, severity, gates and storage threshold, using the
same functions the worker uses, on in-memory hourly band rollups.

- ``scenario_band_rows`` builds labelled synthetic rollups (diurnal, weekly,
  Poisson noise, ingestion gaps, injected events).
- ``run_detector`` recomputes baselines as of each UTC day, from earlier
  buckets only, and scores every active bucket in the window.
- ``summarize`` matches candidates to known events: recall, plus radio events
  outside any known event (false positives) per scored day.

``anomalies_cli --events-csv/--kp-events`` applies the same matching to real
rollups. Synthetic results check behavior; they are not evidence about real
PSK Reporter activity.
"""

import bisect
import random
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.analytics.aggregation.jobs import floor_to_day
from app.analytics.anomalies.config import DEFAULT_SCORING_CONFIG, ScoringConfig
from app.analytics.anomalies.detection import _index_rows, _score_bucket, _specs, snapshot_index
from app.analytics.anomalies.evaluation.models import KnownEvent
from app.analytics.anomalies.evaluation.synthetic import (
    DEFAULT_BANDS,
    SyntheticBand,
    _expected_rate,
    _poisson,
)
from app.analytics.anomalies.models import (
    AnomalyCandidate,
    AnomalyType,
    DimensionKey,
    Resolution,
)
from app.analytics.anomalies.scoring import meets_persist_threshold
from app.analytics.anomalies.service import _snapshots_for

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


@dataclass(frozen=True)
class ScenarioEvent:
    """A multiplicative change in expected activity. ``band=None`` is all bands."""

    start: datetime
    end: datetime
    multiplier: float
    label: str
    band: str | None = None

    def covers(self, bucket: datetime, band: str) -> bool:
        return self.start <= bucket < self.end and self.band in (None, band)

    def known_event(self) -> KnownEvent:
        return KnownEvent(start=self.start, end=self.end, label=self.label, band=self.band)


def scenario_band_rows(
    *,
    days: int,
    seed: int,
    start: datetime = datetime(2026, 6, 1, tzinfo=UTC),
    bands: Sequence[SyntheticBand] = DEFAULT_BANDS,
    events: Sequence[ScenarioEvent] = (),
    gaps: Iterable[datetime] = (),
) -> list[dict[str, Any]]:
    """Hourly band rollup rows. Hours in ``gaps`` have no rows at all (outage)."""

    rng = random.Random(seed)
    skipped = set(gaps)
    rows: list[dict[str, Any]] = []
    for offset in range(days * 24):
        bucket = start + offset * HOUR
        if bucket in skipped:
            continue
        for band in bands:
            expected = _expected_rate(band, bucket)
            for event in events:
                if event.covers(bucket, band.key.band):
                    expected *= event.multiplier
            count = _poisson(rng, expected)
            if count == 0:
                continue
            rows.append(
                {
                    "bucket_start": bucket,
                    "band": band.key.band,
                    "mode": band.key.mode,
                    "observation_count": count,
                    "unique_sender_count": min(max(_poisson(rng, count * 0.25), 1), count),
                    "unique_receiver_count": min(max(_poisson(rng, count * 0.15), 1), count),
                    # No SNR in the scenario: the metric is excluded, not "normal".
                    "snr_sample_count": 0,
                    "snr_min_db": None,
                    "snr_max_db": None,
                    "snr_avg_db": None,
                }
            )
    return rows


@dataclass(frozen=True)
class PipelineRun:
    candidates: tuple[AnomalyCandidate, ...]
    scored_buckets: tuple[datetime, ...]


def run_detector(
    rows: Sequence[Mapping[str, Any]],
    *,
    start: datetime,
    end: datetime,
    config: ScoringConfig = DEFAULT_SCORING_CONFIG,
) -> PipelineRun:
    """Score hourly band buckets in [start, end) the way the worker would.

    Baselines are recomputed as of each bucket's UTC day from earlier buckets
    only, matching ``score_window(..., baseline_source="computed")``.
    """

    resolution: Resolution = "hour"
    by_dimension: dict[DimensionKey, list[dict[str, Any]]] = defaultdict(list)
    for row in sorted(rows, key=lambda r: r["bucket_start"]):
        by_dimension[DimensionKey.band(row["band"], row["mode"])].append(dict(row))
    starts = {dim: [r["bucket_start"] for r in dim_rows] for dim, dim_rows in by_dimension.items()}
    active = sorted({row["bucket_start"] for row in rows})
    row_index = _index_rows({dim: list(dim_rows) for dim, dim_rows in by_dimension.items()})
    specs = _specs(config)
    cohort = config.baseline.cohort(resolution)
    lookback = max(cohort.seasonal_lookback, cohort.fallback_lookback)

    candidates: list[AnomalyCandidate] = []
    scored: list[datetime] = []
    day = floor_to_day(start)
    while day < end:
        window_start = day - lookback
        window = {
            dim: dim_rows[
                bisect.bisect_left(starts[dim], window_start) : bisect.bisect_left(starts[dim], day)
            ]
            for dim, dim_rows in by_dimension.items()
        }
        history = active[bisect.bisect_left(active, window_start) : bisect.bisect_left(active, day)]
        index = snapshot_index(
            _snapshots_for(
                window, resolution, day, history, config.baseline, dimension_type="band"
            ),
            resolution,
        )
        lo = bisect.bisect_left(active, max(day, start))
        hi = bisect.bisect_left(active, min(day + DAY, end))
        for bucket in active[lo:hi]:
            if not index:
                continue
            scored.append(bucket)
            candidates.extend(
                _score_bucket(bucket, resolution, index, row_index, specs, None, config)
            )
        day += DAY
    return PipelineRun(tuple(candidates), tuple(scored))


@dataclass(frozen=True)
class EventMatch:
    event: KnownEvent
    candidates: tuple[AnomalyCandidate, ...]

    @property
    def detected(self) -> bool:
        return bool(self.candidates)


@dataclass(frozen=True)
class DetectionSummary:
    matches: tuple[EventMatch, ...]
    false_positives: tuple[AnomalyCandidate, ...]
    scored_days: int

    @property
    def recall(self) -> float | None:
        if not self.matches:
            return None
        return sum(m.detected for m in self.matches) / len(self.matches)

    @property
    def false_positives_per_day(self) -> float:
        return len(self.false_positives) / self.scored_days if self.scored_days else 0.0


def summarize(
    candidates: Iterable[AnomalyCandidate],
    events: Sequence[KnownEvent],
    *,
    scored_buckets: Iterable[datetime],
    config: ScoringConfig = DEFAULT_SCORING_CONFIG,
    persisted_only: bool = True,
) -> DetectionSummary:
    """Match radio candidates to known events.

    A band candidate matches an event that overlaps its bucket on the same
    band (or on all bands). Station candidates carry no band, so any
    overlapping event matches them. Solar candidates are excluded: they come
    from domain thresholds, not from the learned detector under test.
    """

    radio = [
        c
        for c in candidates
        if c.anomaly_type is not AnomalyType.SOLAR
        and (not persisted_only or meets_persist_threshold(c, config))
    ]
    matched: set[int] = set()
    matches: list[EventMatch] = []
    for event in events:
        hits = tuple(c for c in radio if _overlaps(c, event))
        matched.update(id(c) for c in hits)
        matches.append(EventMatch(event, hits))
    return DetectionSummary(
        matches=tuple(matches),
        false_positives=tuple(c for c in radio if id(c) not in matched),
        scored_days=len({floor_to_day(b) for b in scored_buckets}),
    )


def _overlaps(candidate: AnomalyCandidate, event: KnownEvent) -> bool:
    if candidate.bucket_start >= event.end or candidate.bucket_end <= event.start:
        return False
    if event.band is None or candidate.dimension.dimension_type != "band":
        return True
    return candidate.dimension.primary == event.band
