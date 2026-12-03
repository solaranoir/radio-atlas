import bisect
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.analytics.statistics.cache import StatisticsCache
from app.analytics.statistics.metrics import (
    BandActivityMetrics,
    CorrelationMetrics,
    SignalQualityMetrics,
    SignalQualityRollup,
    StationActivityMetrics,
    calculate_activity_baseline,
    calculate_band_activity,
    calculate_correlation,
    calculate_station_activity,
    combine_signal_quality,
)
from app.analytics.statistics.queries import (
    BucketResolution,
    StationDirection,
    build_band_statistics_query,
    build_solar_statistics_query,
    build_station_statistics_query,
    build_top_stations_query,
)
from app.infrastructure.database.models import (
    AnalyticsBandDaily,
    AnalyticsBandHourly,
    AnalyticsStationDaily,
    AnalyticsStationHourly,
)


@dataclass(frozen=True)
class BandRollup:
    bucket_start: datetime
    band: str
    mode: str
    observation_count: int
    unique_sender_count: int
    unique_receiver_count: int
    snr_sample_count: int
    snr_min_db: int | None
    snr_max_db: int | None
    snr_avg_db: float | None


@dataclass(frozen=True)
class BandStatistics:
    activity: BandActivityMetrics
    signal_quality: SignalQualityMetrics


@dataclass(frozen=True)
class StationStatistics:
    activity: StationActivityMetrics
    signal_quality: SignalQualityMetrics


@dataclass(frozen=True)
class StationRollup:
    bucket_start: datetime
    station_id: int | None
    callsign: str
    direction: str
    observation_count: int
    unique_counterparty_count: int
    snr_sample_count: int
    snr_min_db: int | None
    snr_max_db: int | None
    snr_avg_db: float | None


@dataclass(frozen=True)
class SolarCorrelationPoint:
    """One bucket that feeds the activity correlation."""

    bucket_start: datetime
    solar_value: float
    observation_count: int
    average_snr_db: float | None


@dataclass(frozen=True)
class SolarCorrelationStatistics:
    activity: CorrelationMetrics
    signal_quality: CorrelationMetrics
    points: tuple[SolarCorrelationPoint, ...] = field(default=())


@dataclass(frozen=True)
class SolarRollup:
    bucket_start: datetime
    average_value: float


def get_baseline_window(
    *,
    bucket_start: datetime,
    resolution: BucketResolution,
) -> tuple[datetime, datetime, int]:
    if resolution == "hour":
        bucket_count = 24
        start_time = bucket_start - timedelta(hours=bucket_count)
    else:
        bucket_count = 7
        start_time = bucket_start - timedelta(days=bucket_count)

    return start_time, bucket_start, bucket_count


def build_band_statistics_cache_key(
    *,
    bucket_start: datetime,
    bucket_end: datetime,
    resolution: BucketResolution,
    band: str,
    mode: str,
) -> str:
    return (
        "statistics:band:"
        f"{resolution}:"
        f"{band}:"
        f"{mode}:"
        f"{bucket_start.isoformat()}:"
        f"{bucket_end.isoformat()}"
    )


def serialize_band_statistics(
    statistics: BandStatistics,
) -> dict[str, object]:
    return {
        "activity": {
            "observation_count": statistics.activity.observation_count,
            "active_station_count": statistics.activity.active_station_count,
            "baseline_observation_count": (statistics.activity.baseline_observation_count),
            "opening_strength": statistics.activity.opening_strength,
        },
        "signal_quality": {
            "snr_sample_count": statistics.signal_quality.snr_sample_count,
            "snr_coverage": statistics.signal_quality.snr_coverage,
            "average_snr_db": statistics.signal_quality.average_snr_db,
            "minimum_snr_db": statistics.signal_quality.minimum_snr_db,
            "maximum_snr_db": statistics.signal_quality.maximum_snr_db,
        },
    }


def deserialize_band_statistics(
    value: dict[str, object],
) -> BandStatistics | None:
    activity = value.get("activity")
    signal_quality = value.get("signal_quality")

    if not isinstance(activity, dict) or not isinstance(
        signal_quality,
        dict,
    ):
        return None

    try:
        return BandStatistics(
            activity=BandActivityMetrics(
                observation_count=int(activity["observation_count"]),
                active_station_count=int(activity["active_station_count"]),
                baseline_observation_count=(
                    float(activity["baseline_observation_count"])
                    if activity["baseline_observation_count"] is not None
                    else None
                ),
                opening_strength=(
                    float(activity["opening_strength"])
                    if activity["opening_strength"] is not None
                    else None
                ),
            ),
            signal_quality=SignalQualityMetrics(
                snr_sample_count=int(signal_quality["snr_sample_count"]),
                snr_coverage=(
                    float(signal_quality["snr_coverage"])
                    if signal_quality["snr_coverage"] is not None
                    else None
                ),
                average_snr_db=(
                    float(signal_quality["average_snr_db"])
                    if signal_quality["average_snr_db"] is not None
                    else None
                ),
                minimum_snr_db=(
                    int(signal_quality["minimum_snr_db"])
                    if signal_quality["minimum_snr_db"] is not None
                    else None
                ),
                maximum_snr_db=(
                    int(signal_quality["maximum_snr_db"])
                    if signal_quality["maximum_snr_db"] is not None
                    else None
                ),
            ),
        )
    except (KeyError, TypeError, ValueError):
        return None


class StatisticsService:
    def __init__(
        self,
        session: Session,
        cache: StatisticsCache | None = None,
    ) -> None:
        self._session = session
        self._cache = cache

    def get_band_rollups(
        self,
        *,
        start_time: datetime,
        end_time: datetime,
        resolution: BucketResolution,
        band: str | None = None,
        mode: str | None = None,
    ) -> list[BandRollup]:
        query = build_band_statistics_query(
            start_time=start_time,
            end_time=end_time,
            resolution=resolution,
            band=band,
            mode=mode,
        )

        results: list[BandRollup] = []

        for row in self._session.scalars(query):
            if not isinstance(
                row,
                (AnalyticsBandHourly, AnalyticsBandDaily),
            ):
                continue

            results.append(
                BandRollup(
                    bucket_start=row.bucket_start,
                    band=row.band,
                    mode=row.mode,
                    observation_count=row.observation_count,
                    unique_sender_count=row.unique_sender_count,
                    unique_receiver_count=row.unique_receiver_count,
                    snr_sample_count=row.snr_sample_count,
                    snr_min_db=row.snr_min_db,
                    snr_max_db=row.snr_max_db,
                    snr_avg_db=row.snr_avg_db,
                )
            )

        return results

    def get_band_baseline_counts(
        self,
        *,
        bucket_start: datetime,
        resolution: BucketResolution,
        band: str,
        mode: str,
    ) -> tuple[list[int], int]:
        start_time, end_time, bucket_count = get_baseline_window(
            bucket_start=bucket_start,
            resolution=resolution,
        )

        rollups = self.get_band_rollups(
            start_time=start_time,
            end_time=end_time,
            resolution=resolution,
            band=band,
            mode=mode,
        )

        return (
            [rollup.observation_count for rollup in rollups],
            bucket_count,
        )

    def calculate_band_statistics(
        self,
        *,
        rollups: list[BandRollup],
        baseline_counts: list[int],
        expected_baseline_bucket_count: int,
    ) -> BandStatistics:

        if len(rollups) > 1:
            raise ValueError("Band activity statistics require a single rollup bucket")

        observation_count = sum(rollup.observation_count for rollup in rollups)
        unique_sender_count = sum(rollup.unique_sender_count for rollup in rollups)
        unique_receiver_count = sum(rollup.unique_receiver_count for rollup in rollups)

        baseline = calculate_activity_baseline(
            observation_counts=baseline_counts,
            expected_bucket_count=expected_baseline_bucket_count,
        )

        activity = calculate_band_activity(
            observation_count=observation_count,
            unique_sender_count=unique_sender_count,
            unique_receiver_count=unique_receiver_count,
            baseline_observation_count=baseline,
        )

        signal_quality = combine_signal_quality(
            [
                SignalQualityRollup(
                    observation_count=rollup.observation_count,
                    snr_sample_count=rollup.snr_sample_count,
                    snr_avg_db=rollup.snr_avg_db,
                    snr_min_db=rollup.snr_min_db,
                    snr_max_db=rollup.snr_max_db,
                )
                for rollup in rollups
            ]
        )

        return BandStatistics(
            activity=activity,
            signal_quality=signal_quality,
        )

    def get_station_rollups(
        self,
        *,
        start_time: datetime,
        end_time: datetime,
        resolution: BucketResolution,
        callsign: str | None = None,
        direction: StationDirection | None = None,
        callsigns: Sequence[str] | None = None,
    ) -> list[StationRollup]:
        query = build_station_statistics_query(
            start_time=start_time,
            end_time=end_time,
            resolution=resolution,
            callsign=callsign,
            direction=direction,
            callsigns=callsigns,
        )

        results: list[StationRollup] = []

        for row in self._session.scalars(query):
            if not isinstance(
                row,
                (AnalyticsStationHourly, AnalyticsStationDaily),
            ):
                continue

            results.append(
                StationRollup(
                    bucket_start=row.bucket_start,
                    station_id=row.station_id,
                    callsign=row.callsign,
                    direction=row.direction,
                    observation_count=row.observation_count,
                    unique_counterparty_count=row.unique_counterparty_count,
                    snr_sample_count=row.snr_sample_count,
                    snr_min_db=row.snr_min_db,
                    snr_max_db=row.snr_max_db,
                    snr_avg_db=row.snr_avg_db,
                )
            )

        return results

    def get_top_station_callsigns(
        self,
        *,
        start_time: datetime,
        end_time: datetime,
        resolution: BucketResolution,
        limit: int,
    ) -> list[str]:
        """Callsigns with the most observations in the range, busiest first."""

        query = build_top_stations_query(
            start_time=start_time,
            end_time=end_time,
            resolution=resolution,
            limit=limit,
        )

        return list(self._session.scalars(query))

    def calculate_station_statistics(
        self,
        *,
        rollups: list[StationRollup],
    ) -> StationStatistics:
        sender_activity = sum(
            rollup.observation_count for rollup in rollups if rollup.direction == "sender"
        )
        receiver_activity = sum(
            rollup.observation_count for rollup in rollups if rollup.direction == "receiver"
        )

        activity = calculate_station_activity(
            sender_activity=sender_activity,
            receiver_activity=receiver_activity,
        )

        signal_quality = combine_signal_quality(
            [
                SignalQualityRollup(
                    observation_count=rollup.observation_count,
                    snr_sample_count=rollup.snr_sample_count,
                    snr_avg_db=rollup.snr_avg_db,
                    snr_min_db=rollup.snr_min_db,
                    snr_max_db=rollup.snr_max_db,
                )
                for rollup in rollups
            ]
        )

        return StationStatistics(
            activity=activity,
            signal_quality=signal_quality,
        )

    def get_band_statistics(
        self,
        *,
        bucket_start: datetime,
        bucket_end: datetime,
        resolution: BucketResolution,
        band: str,
        mode: str,
    ) -> BandStatistics:

        cache_key = build_band_statistics_cache_key(
            bucket_start=bucket_start,
            bucket_end=bucket_end,
            resolution=resolution,
            band=band,
            mode=mode,
        )

        if self._cache is not None:
            cached_value = self._cache.get(cache_key)

            if cached_value is not None:
                cached_statistics = deserialize_band_statistics(cached_value)

                if cached_statistics is not None:
                    return cached_statistics

        rollups = self.get_band_rollups(
            start_time=bucket_start,
            end_time=bucket_end,
            resolution=resolution,
            band=band,
            mode=mode,
        )

        baseline_counts, expected_bucket_count = self.get_band_baseline_counts(
            bucket_start=bucket_start,
            resolution=resolution,
            band=band,
            mode=mode,
        )

        statistics = self.calculate_band_statistics(
            rollups=rollups,
            baseline_counts=baseline_counts,
            expected_baseline_bucket_count=expected_bucket_count,
        )

        if self._cache is not None:
            self._cache.set(
                cache_key,
                serialize_band_statistics(statistics),
            )

        return statistics

    def get_band_statistics_series(
        self,
        *,
        start_time: datetime,
        end_time: datetime,
        resolution: BucketResolution,
        band: str | None = None,
        mode: str | None = None,
    ) -> list[tuple[BandRollup, BandStatistics]]:
        """Statistics for every band bucket in the range, from two queries.

        Matches ``get_band_statistics`` bucket by bucket: each baseline is the
        same band and mode over the preceding window (24 hours or 7 days).
        """

        rollups = self.get_band_rollups(
            start_time=start_time,
            end_time=end_time,
            resolution=resolution,
            band=band,
            mode=mode,
        )

        if not rollups:
            return []

        history_start, _, _ = get_baseline_window(
            bucket_start=rollups[0].bucket_start,
            resolution=resolution,
        )
        history = self.get_band_rollups(
            start_time=history_start,
            end_time=rollups[0].bucket_start,
            resolution=resolution,
            band=band,
            mode=mode,
        )

        starts: dict[tuple[str, str], list[datetime]] = {}
        counts: dict[tuple[str, str], list[int]] = {}

        for rollup in sorted(
            [*history, *rollups],
            key=lambda item: item.bucket_start,
        ):
            key = (rollup.band, rollup.mode)
            starts.setdefault(key, []).append(rollup.bucket_start)
            counts.setdefault(key, []).append(rollup.observation_count)

        results: list[tuple[BandRollup, BandStatistics]] = []

        for rollup in rollups:
            key = (rollup.band, rollup.mode)
            window_start, window_end, bucket_count = get_baseline_window(
                bucket_start=rollup.bucket_start,
                resolution=resolution,
            )
            lo = bisect.bisect_left(starts[key], window_start)
            hi = bisect.bisect_left(starts[key], window_end)

            results.append(
                (
                    rollup,
                    self.calculate_band_statistics(
                        rollups=[rollup],
                        baseline_counts=counts[key][lo:hi],
                        expected_baseline_bucket_count=bucket_count,
                    ),
                )
            )

        return results

    def get_solar_rollups(
        self,
        *,
        start_time: datetime,
        end_time: datetime,
        resolution: BucketResolution,
        observation_type: str,
    ) -> list[SolarRollup]:
        query = build_solar_statistics_query(
            start_time=start_time,
            end_time=end_time,
            resolution=resolution,
            observation_type=observation_type,
        )

        rows = self._session.execute(query).all()

        return [
            SolarRollup(
                bucket_start=row.bucket_start,
                average_value=float(row.average_value),
            )
            for row in rows
        ]

    def calculate_solar_correlations(
        self,
        *,
        band_rollups: list[BandRollup],
        solar_rollups: list[SolarRollup],
    ) -> SolarCorrelationStatistics:
        solar_by_bucket = {rollup.bucket_start: rollup.average_value for rollup in solar_rollups}

        activity_by_bucket: dict[datetime, int] = {}

        for rollup in band_rollups:
            activity_by_bucket[rollup.bucket_start] = (
                activity_by_bucket.get(rollup.bucket_start, 0) + rollup.observation_count
            )

        activity_pairs: list[tuple[float, float]] = []

        for bucket_start, observation_count in activity_by_bucket.items():
            solar_value = solar_by_bucket.get(bucket_start)

            if solar_value is None:
                continue

            activity_pairs.append(
                (
                    solar_value,
                    float(observation_count),
                )
            )

        snr_sum_by_bucket: dict[datetime, float] = {}
        snr_count_by_bucket: dict[datetime, int] = {}

        for rollup in band_rollups:
            if rollup.snr_sample_count <= 0 or rollup.snr_avg_db is None:
                continue

            snr_sum_by_bucket[rollup.bucket_start] = (
                snr_sum_by_bucket.get(rollup.bucket_start, 0.0)
                + rollup.snr_avg_db * rollup.snr_sample_count
            )
            snr_count_by_bucket[rollup.bucket_start] = (
                snr_count_by_bucket.get(rollup.bucket_start, 0) + rollup.snr_sample_count
            )

        signal_quality_pairs: list[tuple[float, float]] = []

        for bucket_start, snr_sum in snr_sum_by_bucket.items():
            solar_value = solar_by_bucket.get(bucket_start)

            if solar_value is None:
                continue

            average_snr = snr_sum / snr_count_by_bucket[bucket_start]

            signal_quality_pairs.append(
                (
                    solar_value,
                    average_snr,
                )
            )

        points = tuple(
            SolarCorrelationPoint(
                bucket_start=bucket_start,
                solar_value=solar_by_bucket[bucket_start],
                observation_count=observation_count,
                average_snr_db=(
                    snr_sum_by_bucket[bucket_start] / snr_count_by_bucket[bucket_start]
                    if bucket_start in snr_sum_by_bucket
                    else None
                ),
            )
            for bucket_start, observation_count in sorted(activity_by_bucket.items())
            if bucket_start in solar_by_bucket
        )

        return SolarCorrelationStatistics(
            activity=calculate_correlation(activity_pairs),
            signal_quality=calculate_correlation(signal_quality_pairs),
            points=points,
        )

    def get_solar_correlations(
        self,
        *,
        start_time: datetime,
        end_time: datetime,
        resolution: BucketResolution,
        observation_type: str,
        band: str | None = None,
        mode: str | None = None,
    ) -> SolarCorrelationStatistics:
        band_rollups = self.get_band_rollups(
            start_time=start_time,
            end_time=end_time,
            resolution=resolution,
            band=band,
            mode=mode,
        )

        solar_rollups = self.get_solar_rollups(
            start_time=start_time,
            end_time=end_time,
            resolution=resolution,
            observation_type=observation_type,
        )

        return self.calculate_solar_correlations(
            band_rollups=band_rollups,
            solar_rollups=solar_rollups,
        )
