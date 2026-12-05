"""Retrieve evidence for an anomaly, a time window or a path (Phase 4 Story 1.2).

``EvidenceRetriever.retrieve(subject)`` gathers every relevant fact it can
find, unranked, plus the gaps it found instead. Story 1.3 scores, ranks and
selects the items that go into an ``EvidenceBundle``.

Sources, cheapest first:

- **Anomalies** (stored events): the subject's own event, then events that
  overlap its window and concern its band, its stations or the Sun.
- **Band rollups**: activity per band and mode over the window.
- **Band statistics**: activity against the previous 24 hours, for one bucket.
- **Station rollups**: activity of the subject's callsigns, all bands.
- **Solar readings**: Kp and solar flux, with a lookback because NOAA
  publishes them every few minutes to once a day.
- **Raw spots**: reports between the two stations of a path subject. This is
  the only raw-spot scan; it is limited to one hour, runs in a savepoint, and
  a timeout (the API's 30 s statement limit) becomes a gap, not an error.

Windows of up to 48 hours use hourly rollups and longer ones daily rollups.
Rollup windows are widened to whole buckets, and each item's window says
exactly what it covers. No model is called here.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import distinct, func, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.ai.evidence.models import (
    AnomalySource,
    Evidence,
    EvidenceConfidence,
    EvidenceGap,
    EvidenceKind,
    EvidenceMetric,
    EvidenceSubject,
    ObservationFilter,
    ObservationLink,
    ObservationsSource,
    RollupSource,
    StatisticSource,
)
from app.analytics.aggregation.jobs import floor_to_day, floor_to_hour
from app.analytics.anomalies.config import DEFAULT_SCORING_CONFIG
from app.analytics.anomalies.models import DimensionKey
from app.analytics.anomalies.sources import SourceKind, source_spec
from app.analytics.statistics.metrics import SignalQualityRollup, combine_signal_quality
from app.analytics.statistics.service import StatisticsService
from app.infrastructure.database.models import (
    AnalyticsBandDaily,
    AnalyticsBandHourly,
    AnomalyEvent,
    SolarCondition,
    Spot,
)
from app.repositories.anomalies import get_anomaly, list_anomalies, retained_since

# Version of this retrieval code; stored in bundles for regression comparisons.
BUILDER_VERSION = "retrieval-2"
# Longest window read from hourly rollups; longer windows use daily rollups.
MAX_HOURLY_WINDOW = timedelta(hours=48)
# Raw spot scans are slow on the production database (0.1 CPU), so the path
# query only runs for windows up to an hour.
MAX_RAW_PATH_WINDOW = timedelta(hours=1)
# Related anomalies retrieved per subject, newest and most severe first.
MAX_RELATED_ANOMALIES = 10
# Overlapping events read before filtering by band and callsign.
RELATED_ANOMALY_PAGE = 200
# How far before the window to look for the latest solar reading.
SOLAR_LOOKBACK = {
    "kp_index": timedelta(hours=3),
    "solar_flux": timedelta(days=1),
}
# Observation counts below which confidence drops (spot-based facts).
LOW_SAMPLE_COUNT = 20
MEDIUM_SAMPLE_COUNT = 200

Resolution = Literal["hour", "day"]


class SubjectNotFoundError(LookupError):
    """The subject names an anomaly that does not exist."""


@dataclass
class Retrieval:
    """Everything retrieved for one subject, unranked."""

    subject: EvidenceSubject
    items: list[Evidence] = field(default_factory=list)
    gaps: list[EvidenceGap] = field(default_factory=list)

    def gap(self, kind: EvidenceKind, reason: str) -> None:
        self.gaps.append(EvidenceGap(kind=kind, reason=reason))


@dataclass(frozen=True)
class _Scope:
    """The subject's window widened to whole rollup buckets."""

    resolution: Resolution
    start: datetime
    end: datetime

    @classmethod
    def of(cls, subject: EvidenceSubject) -> _Scope:
        if subject.end_time - subject.start_time <= MAX_HOURLY_WINDOW:
            start = floor_to_hour(subject.start_time)
            end = floor_to_hour(subject.end_time)
            step = timedelta(hours=1)
            resolution: Resolution = "hour"
        else:
            start = floor_to_day(subject.start_time)
            end = floor_to_day(subject.end_time)
            step = timedelta(days=1)
            resolution = "day"
        if end < subject.end_time:
            end += step
        return cls(resolution, start, end)

    @property
    def step(self) -> timedelta:
        return timedelta(hours=1) if self.resolution == "hour" else timedelta(days=1)

    @property
    def bucket_count(self) -> int:
        return int((self.end - self.start) / self.step)


def assess_confidence(
    *,
    sample_count: int | None,
    coverage: float | None,
    baseline_quality: Literal["sufficient", "sparse", "degenerate"] | None = None,
    low_below: int = LOW_SAMPLE_COUNT,
    high_from: int = MEDIUM_SAMPLE_COUNT,
    reasons: Iterable[str] = (),
) -> EvidenceConfidence:
    """A first confidence level from data sufficiency; Story 1.3 may refine it."""

    notes = list(reasons)
    rank = 2  # high
    if sample_count is not None and sample_count < low_below:
        rank = 0
        notes.append(f"only {sample_count} observations")
    elif sample_count is not None and sample_count < high_from:
        rank = min(rank, 1)
        notes.append(f"{sample_count} observations")
    if coverage is not None and coverage < 0.5:
        rank = 0
        notes.append(f"data for {coverage:.0%} of the window")
    elif coverage is not None and coverage < 0.9:
        rank = min(rank, 1)
        notes.append(f"data for {coverage:.0%} of the window")
    if baseline_quality == "degenerate":
        rank = 0
        notes.append("baseline has almost no spread")
    elif baseline_quality == "sparse":
        rank = min(rank, 1)
        notes.append("baseline built from little activity")
    levels: tuple[Literal["low"], Literal["medium"], Literal["high"]] = ("low", "medium", "high")
    level = levels[rank]
    return EvidenceConfidence(
        level=level,
        sample_count=sample_count,
        coverage=coverage,
        baseline_quality=baseline_quality,
        reasons=tuple(notes),
    )


def _span(start: datetime, end: datetime) -> str:
    """'14:00-15:00 UTC on 2026-11-20'; whole days as dates, anything else with times."""

    start, end = start.astimezone(UTC), end.astimezone(UTC)
    last = end - timedelta(microseconds=1)
    if end - start <= timedelta(days=1) and start.date() == last.date():
        return f"{start:%H:%M}-{end:%H:%M} UTC on {start:%Y-%m-%d}"
    if start.time() == end.time() == datetime.min.time():
        return f"{start:%Y-%m-%d} to {last:%Y-%m-%d} UTC"
    return f"{start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M} UTC"


def _count(number: int, noun: str) -> str:
    """'1 report', '41,230 reports'."""

    return f"{number:,} {noun}" if number == 1 else f"{number:,} {noun}s"


def _amount(value: float) -> str:
    """Whole numbers with separators; small averages keep two significant digits."""

    return f"{value:,.0f}" if abs(value) >= 10 else f"{value:.2g}"


def _db(value: float | None) -> str:
    return "no SNR reports" if value is None else f"average SNR {value:.1f} dB"


class EvidenceRetriever:
    """Gathers evidence for subjects from one database session (read-only)."""

    def __init__(
        self, session: Session, *, detector_version: str = DEFAULT_SCORING_CONFIG.version
    ) -> None:
        self._session = session
        self._statistics = StatisticsService(session)
        self._detector_version = detector_version
        self._retained: dict[SourceKind, datetime | None] = {}

    def retrieve(self, subject: EvidenceSubject) -> Retrieval:
        result = Retrieval(subject)
        scope = _Scope.of(subject)
        coverage = self._coverage(scope)
        steps: tuple[Callable[[Retrieval, _Scope, float | None], None], ...] = (
            self._anomalies,
            self._band_activity,
            self._band_statistics,
            self._stations,
            self._path,
            self._solar,
        )
        for step in steps:
            step(result, scope, coverage)
        return result

    # Shared helpers

    def _is_retained(self, kind: SourceKind, start: datetime) -> bool:
        if kind not in self._retained:
            self._retained[kind] = retained_since(self._session, kind)
        oldest = self._retained[kind]
        return oldest is not None and oldest <= start

    def _link(
        self, kind: SourceKind, start: datetime, end: datetime, **filters: str
    ) -> ObservationLink:
        return ObservationLink(
            kind=kind,
            start_time=start,
            end_time=end,
            filters=ObservationFilter(**filters),
            retained=self._is_retained(kind, start),
        )

    def _coverage(self, scope: _Scope) -> float | None:
        """Share of the window's buckets with any band rollup: ingestion coverage."""

        model = AnalyticsBandHourly if scope.resolution == "hour" else AnalyticsBandDaily
        buckets = self._session.scalar(
            select(func.count(distinct(model.bucket_start))).where(
                model.bucket_start >= scope.start, model.bucket_start < scope.end
            )
        )
        return min((buckets or 0) / scope.bucket_count, 1.0)

    # Anomalies

    def _anomalies(self, result: Retrieval, scope: _Scope, coverage: float | None) -> None:
        subject = result.subject
        seen: set[uuid.UUID] = set()
        if subject.anomaly_id is not None:
            event = get_anomaly(self._session, subject.anomaly_id)
            if event is None:
                raise SubjectNotFoundError(f"Anomaly {subject.anomaly_id} not found")
            result.items.append(self._anomaly_evidence(event))
            seen.add(event.id)

        related = list_anomalies(
            self._session,
            detector_version=self._detector_version,
            start_time=subject.start_time,
            # The repository's end bound is inclusive of bucket starts.
            end_time=subject.end_time - timedelta(microseconds=1),
            # Filtered by scope below, so read a wider page than we keep.
            limit=RELATED_ANOMALY_PAGE,
        )
        for event in related:
            if event.id not in seen and self._concerns(subject, event):
                result.items.append(self._anomaly_evidence(event))
                seen.add(event.id)
            if len(seen) > MAX_RELATED_ANOMALIES:
                break

    @staticmethod
    def _concerns(subject: EvidenceSubject, event: AnomalyEvent) -> bool:
        """Solar events always; band and station events when they match the scope."""

        dimension = DimensionKey.parse(event.dimension_type, event.dimension_key)
        if dimension.dimension_type == "solar":
            return True
        if dimension.dimension_type == "band":
            return (subject.band is None or subject.band == dimension.primary) and (
                subject.mode is None or subject.mode == dimension.secondary
            )
        callsigns = {subject.callsign, subject.sender, subject.receiver} - {None}
        return not callsigns or dimension.primary in callsigns

    def _anomaly_evidence(self, event: AnomalyEvent) -> Evidence:
        spec = source_spec(event)
        evidence = event.evidence or {}
        primary = next(
            (
                signal
                for signal in evidence.get("signals", [])
                if signal.get("metric") == event.primary_metric
            ),
            None,
        )
        metrics = [
            EvidenceMetric(name="severity", value=event.severity),
            EvidenceMetric(name="score", value=event.score),
        ]
        if event.robust_z is not None:
            metrics.append(EvidenceMetric(name="robust_z", value=event.robust_z))
        if primary is not None:
            metrics.append(
                EvidenceMetric(
                    name=_metric_name(event.primary_metric),
                    value=primary.get("actual_value"),
                    expected=primary.get("expected_value"),
                )
            )
        solar = evidence.get("solar") or {}
        if solar.get("kp_max") is not None:
            metrics.append(EvidenceMetric(name="kp_max", value=solar["kp_max"]))
        dimension = event.dimension_key.replace("|", ", ").replace("=", " ")
        explanation = evidence.get("explanation") or "No explanation stored."
        statement = (
            f"{event.severity.capitalize()} {event.anomaly_type} anomaly ({dimension}), "
            f"{_span(event.bucket_start, event.bucket_end)}: {explanation}"
        )
        quality = primary.get("baseline_quality") if primary else None
        return Evidence(
            kind="anomaly",
            statement=statement[:500],
            window_start=event.bucket_start,
            window_end=event.bucket_end,
            metrics=tuple(metrics),
            source=AnomalySource(anomaly_id=event.id, detector_version=event.detector_version),
            observations=self._link(spec.kind, spec.start_time, spec.end_time, **spec.filters),
            confidence=assess_confidence(
                sample_count=None,
                coverage=None,
                baseline_quality=quality
                if quality in ("sufficient", "sparse", "degenerate")
                else None,
            ),
        )

    # Band activity from rollups

    def _band_activity(self, result: Retrieval, scope: _Scope, coverage: float | None) -> None:
        subject = result.subject
        rollups = self._statistics.get_band_rollups(
            start_time=scope.start,
            end_time=scope.end,
            resolution=scope.resolution,
            band=subject.band,
            mode=subject.mode,
        )
        groups: dict[tuple[str, str], list[Any]] = defaultdict(list)
        for rollup in rollups:
            groups[(rollup.band, rollup.mode)].append(rollup)
        if not groups:
            scope_name = " ".join(part for part in (subject.band, subject.mode) if part)
            result.gap(
                "band_activity",
                f"No {scope_name + ' ' if scope_name else ''}band activity was recorded "
                f"{_span(scope.start, scope.end)}.",
            )
            return

        single = scope.bucket_count == 1
        table: Literal["analytics_band_hourly", "analytics_band_daily"] = (
            "analytics_band_hourly" if scope.resolution == "hour" else "analytics_band_daily"
        )
        for (band, mode), rows in sorted(groups.items()):
            count = sum(row.observation_count for row in rows)
            quality = combine_signal_quality(
                [
                    SignalQualityRollup(
                        observation_count=row.observation_count,
                        snr_sample_count=row.snr_sample_count,
                        snr_avg_db=row.snr_avg_db,
                        snr_min_db=row.snr_min_db,
                        snr_max_db=row.snr_max_db,
                    )
                    for row in rows
                ]
            )
            senders = max(row.unique_sender_count for row in rows)
            receivers = max(row.unique_receiver_count for row in rows)
            # Unique counts can't be summed across buckets; report the busiest one.
            prefix = "unique" if single else f"peak_{scope.resolution}ly_unique"
            unit_word = "" if single else f" (most in one {scope.resolution})"
            result.items.append(
                Evidence(
                    kind="band_activity",
                    statement=(
                        f"{band} {mode} had {_count(count, 'report')} from "
                        f"{_count(senders, 'sender')} to {_count(receivers, 'receiver')}"
                        f"{unit_word}, {_db(quality.average_snr_db)}, "
                        f"{_span(scope.start, scope.end)}."
                    ),
                    window_start=scope.start,
                    window_end=scope.end,
                    metrics=(
                        EvidenceMetric(name="observation_count", value=count),
                        EvidenceMetric(name=f"{prefix}_sender_count", value=senders),
                        EvidenceMetric(name=f"{prefix}_receiver_count", value=receivers),
                        EvidenceMetric(name="snr_avg_db", value=quality.average_snr_db, unit="dB"),
                        EvidenceMetric(name="snr_min_db", value=quality.minimum_snr_db, unit="dB"),
                        EvidenceMetric(name="snr_max_db", value=quality.maximum_snr_db, unit="dB"),
                    ),
                    source=RollupSource(
                        table=table, bucket_start=scope.start, bucket_end=scope.end
                    ),
                    observations=self._link("spots", scope.start, scope.end, band=band, mode=mode),
                    confidence=assess_confidence(sample_count=count, coverage=coverage),
                )
            )

    # Band statistics against the previous 24 buckets

    def _band_statistics(self, result: Retrieval, scope: _Scope, coverage: float | None) -> None:
        subject = result.subject
        if scope.bucket_count != 1 or subject.band is None or subject.mode is None:
            return
        statistics = self._statistics.get_band_statistics(
            bucket_start=scope.start,
            bucket_end=scope.end,
            resolution=scope.resolution,
            band=subject.band,
            mode=subject.mode,
        )
        activity = statistics.activity
        if activity.baseline_observation_count is None or activity.opening_strength is None:
            return
        baseline_buckets = 24 if scope.resolution == "hour" else 7
        baseline_start = scope.start - scope.step * baseline_buckets
        result.items.append(
            Evidence(
                kind="statistic",
                statement=(
                    f"{subject.band} {subject.mode} had {activity.observation_count:,} reports "
                    f"{_span(scope.start, scope.end)}, "
                    f"{_amount(activity.opening_strength)} times the "
                    f"average of {_amount(activity.baseline_observation_count)} per "
                    f"{scope.resolution} over the previous {baseline_buckets} {scope.resolution}s."
                ),
                window_start=baseline_start,
                window_end=scope.end,
                metrics=(
                    EvidenceMetric(
                        name="observation_count",
                        value=activity.observation_count,
                        expected=activity.baseline_observation_count,
                    ),
                    EvidenceMetric(name="opening_strength", value=activity.opening_strength),
                ),
                source=StatisticSource(
                    statistic="bands",
                    params={
                        "band": subject.band,
                        "mode": subject.mode,
                        "resolution": scope.resolution,
                        "bucket_start": scope.start.isoformat(),
                    },
                ),
                observations=self._link(
                    "spots", baseline_start, scope.end, band=subject.band, mode=subject.mode
                ),
                confidence=assess_confidence(
                    sample_count=activity.observation_count, coverage=coverage
                ),
            )
        )

    # Station activity from rollups

    def _stations(self, result: Retrieval, scope: _Scope, coverage: float | None) -> None:
        subject = result.subject
        callsigns = sorted(
            {name for name in (subject.callsign, subject.sender, subject.receiver) if name}
        )
        if not callsigns:
            return
        rollups = self._statistics.get_station_rollups(
            start_time=scope.start,
            end_time=scope.end,
            resolution=scope.resolution,
            callsigns=callsigns,
        )
        groups: dict[tuple[str, str], list[Any]] = defaultdict(list)
        for rollup in rollups:
            groups[(rollup.callsign, rollup.direction)].append(rollup)
        table: Literal["analytics_station_hourly", "analytics_station_daily"] = (
            "analytics_station_hourly" if scope.resolution == "hour" else "analytics_station_daily"
        )
        single = scope.bucket_count == 1
        for callsign in callsigns:
            if not any(key[0] == callsign for key in groups):
                result.gap(
                    "station_activity",
                    f"{callsign} was not heard and heard no one {_span(scope.start, scope.end)}.",
                )
                continue
            for direction in ("sender", "receiver"):
                rows = groups.get((callsign, direction))
                if not rows:
                    continue
                count = sum(row.observation_count for row in rows)
                partners = max(row.unique_counterparty_count for row in rows)
                quality = combine_signal_quality(
                    [
                        SignalQualityRollup(
                            observation_count=row.observation_count,
                            snr_sample_count=row.snr_sample_count,
                            snr_avg_db=row.snr_avg_db,
                            snr_min_db=row.snr_min_db,
                            snr_max_db=row.snr_max_db,
                        )
                        for row in rows
                    ]
                )
                verb = "was heard" if direction == "sender" else "heard"
                other = "receiver" if direction == "sender" else "sender"
                partner_name = (
                    "unique_counterparty_count"
                    if single
                    else f"peak_{scope.resolution}ly_unique_counterparty_count"
                )
                result.items.append(
                    Evidence(
                        kind="station_activity",
                        statement=(
                            f"{callsign} {verb} {_count(count, 'time')} across all bands, "
                            f"by up to {_count(partners, other)}, {_db(quality.average_snr_db)}, "
                            f"{_span(scope.start, scope.end)}."
                        ),
                        window_start=scope.start,
                        window_end=scope.end,
                        metrics=(
                            EvidenceMetric(name="observation_count", value=count),
                            EvidenceMetric(name=partner_name, value=partners),
                            EvidenceMetric(
                                name="snr_avg_db", value=quality.average_snr_db, unit="dB"
                            ),
                        ),
                        source=RollupSource(
                            table=table, bucket_start=scope.start, bucket_end=scope.end
                        ),
                        observations=self._link(
                            "spots",
                            scope.start,
                            scope.end,
                            callsign=callsign,
                            direction=direction,
                        ),
                        confidence=assess_confidence(sample_count=count, coverage=coverage),
                    )
                )

    # Raw spots between the two stations of a path

    def _path(self, result: Retrieval, scope: _Scope, coverage: float | None) -> None:
        subject = result.subject
        if subject.type != "path" or subject.sender is None or subject.receiver is None:
            return
        start, end = subject.start_time, subject.end_time
        if end - start > MAX_RAW_PATH_WINDOW:
            result.gap(
                "path_activity",
                "Reports between the two stations are only read for windows of an hour or less.",
            )
            return
        if not self._is_retained("spots", start):
            result.gap(
                "path_activity",
                f"Raw reports for {_span(start, end)} have aged out of storage.",
            )
            return
        pairs = ((subject.sender, subject.receiver), (subject.receiver, subject.sender))
        query = (
            select(
                Spot.sender_callsign,
                func.count(Spot.id),
                func.count(Spot.snr_db),
                func.avg(Spot.snr_db),
                func.min(Spot.snr_db),
                func.max(Spot.snr_db),
                func.min(Spot.observed_at),
                func.max(Spot.observed_at),
                func.array_agg(distinct(Spot.band)),
            )
            .where(
                Spot.observed_at >= start,
                Spot.observed_at < end,
                or_(
                    *(
                        (Spot.sender_callsign == sender) & (Spot.receiver_callsign == receiver)
                        for sender, receiver in pairs
                    )
                ),
            )
            .group_by(Spot.sender_callsign)
        )
        if subject.band is not None:
            query = query.where(Spot.band == subject.band)
        try:
            with self._session.begin_nested():
                rows = {row[0]: row for row in self._session.execute(query)}
        except DBAPIError:
            result.gap("path_activity", "Reading reports between the two stations timed out.")
            return
        for sender, receiver in pairs:
            row = rows.get(sender)
            if row is None:
                result.gap(
                    "path_activity",
                    f"No reports of {sender} heard by {receiver} {_span(start, end)}.",
                )
                continue
            _, count, snr_count, snr_avg, snr_min, snr_max, first, last, bands = row
            band_list = sorted(band for band in bands if band is not None)
            snr_avg_value = float(snr_avg) if snr_avg is not None else None
            filters = {"sender": sender, "receiver": receiver}
            if subject.band is not None:
                filters["band"] = subject.band
            result.items.append(
                Evidence(
                    kind="path_activity",
                    statement=(
                        f"{receiver} heard {sender} {_count(count, 'time')}"
                        f"{' on ' + ', '.join(band_list) if band_list else ''} between "
                        f"{first:%H:%M} and {last:%H:%M} UTC, {_db(snr_avg_value)}"
                        f"{f' (best {snr_max} dB)' if snr_max is not None else ''}."
                    ),
                    window_start=start,
                    window_end=end,
                    metrics=(
                        EvidenceMetric(name="observation_count", value=count),
                        EvidenceMetric(name="snr_sample_count", value=snr_count),
                        EvidenceMetric(name="snr_avg_db", value=snr_avg_value, unit="dB"),
                        EvidenceMetric(name="snr_min_db", value=snr_min, unit="dB"),
                        EvidenceMetric(name="snr_max_db", value=snr_max, unit="dB"),
                        EvidenceMetric(name="bands", value=", ".join(band_list) or None),
                        EvidenceMetric(name="first_heard_at", value=first.isoformat()),
                        EvidenceMetric(name="last_heard_at", value=last.isoformat()),
                    ),
                    source=ObservationsSource(),
                    observations=self._link("spots", start, end, **filters),
                    confidence=assess_confidence(
                        sample_count=count, coverage=None, low_below=2, high_from=3
                    ),
                )
            )

    # Solar readings

    def _solar(self, result: Retrieval, scope: _Scope, coverage: float | None) -> None:
        subject = result.subject
        for observation_type, lookback in SOLAR_LOOKBACK.items():
            start = subject.start_time - lookback
            end = subject.end_time
            rows = self._session.execute(
                select(SolarCondition.observed_at, SolarCondition.value)
                .where(
                    SolarCondition.observation_type == observation_type,
                    SolarCondition.observed_at >= start,
                    SolarCondition.observed_at < end,
                    SolarCondition.value.is_not(None),
                )
                .order_by(SolarCondition.observed_at)
            ).all()
            kind: EvidenceKind = "solar_condition"
            metrics: tuple[EvidenceMetric, ...]
            if not rows:
                result.gap(kind, f"No {observation_type} readings from {_span(start, end)}.")
                continue
            latest_at, latest = rows[-1]
            in_window = [value for at, value in rows if at >= subject.start_time]
            peak = max(in_window) if in_window else latest
            if observation_type == "kp_index":
                statement = (
                    f"Kp was {latest:g} at {latest_at:%Y-%m-%d %H:%M} UTC"
                    f"{f', peaking at {peak:g} in the window' if peak != latest else ''}."
                )
                metrics = (
                    EvidenceMetric(name="kp_latest", value=latest),
                    EvidenceMetric(name="kp_max", value=peak),
                    EvidenceMetric(name="kp_latest_at", value=latest_at.isoformat()),
                )
            else:
                statement = f"Solar flux was {latest:g} SFU at {latest_at:%Y-%m-%d %H:%M} UTC."
                metrics = (
                    EvidenceMetric(name="solar_flux", value=latest, unit="SFU"),
                    EvidenceMetric(name="solar_flux_at", value=latest_at.isoformat()),
                )
            result.items.append(
                Evidence(
                    kind=kind,
                    statement=statement,
                    window_start=start,
                    window_end=end,
                    metrics=metrics,
                    source=ObservationsSource(),
                    observations=self._link(
                        "solar_conditions", start, end, observation_type=observation_type
                    ),
                    confidence=assess_confidence(
                        sample_count=len(rows), coverage=None, low_below=1, high_from=1
                    ),
                )
            )


def _metric_name(metric: str) -> str:
    """Anomaly metric names as evidence metric names (snake_case)."""

    cleaned = "".join(char if char.isalnum() else "_" for char in metric.lower()).strip("_")
    return cleaned if cleaned and cleaned[0].isalpha() else f"metric_{cleaned}"
