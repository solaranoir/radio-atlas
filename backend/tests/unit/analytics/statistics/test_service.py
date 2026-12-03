from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch

import pytest
from sqlalchemy.orm import Session

from app.analytics.statistics.cache import StatisticsCache
from app.analytics.statistics.service import (
    BandRollup,
    SolarRollup,
    StationRollup,
    StatisticsService,
    get_baseline_window,
)


def test_calculate_band_statistics() -> None:
    service = StatisticsService(Mock(spec=Session))

    rollup = BandRollup(
        bucket_start=datetime(2026, 9, 23, 12, tzinfo=UTC),
        band="20m",
        mode="FT8",
        observation_count=120,
        unique_sender_count=30,
        unique_receiver_count=40,
        snr_sample_count=60,
        snr_min_db=-24,
        snr_max_db=8,
        snr_avg_db=-7.5,
    )

    result = service.calculate_band_statistics(
        rollups=[rollup],
        baseline_counts=[40, 60, 80],
        expected_baseline_bucket_count=3,
    )

    assert result.activity.observation_count == 120
    assert result.activity.active_station_count == 70
    assert result.activity.baseline_observation_count == pytest.approx(60.0)
    assert result.activity.opening_strength == pytest.approx(2.0)

    assert result.signal_quality.snr_sample_count == 60
    assert result.signal_quality.snr_coverage == pytest.approx(0.5)
    assert result.signal_quality.average_snr_db == pytest.approx(-7.5)
    assert result.signal_quality.minimum_snr_db == -24
    assert result.signal_quality.maximum_snr_db == 8


def test_calculate_band_statistics_rejects_multiple_buckets() -> None:
    service = StatisticsService(Mock(spec=Session))

    rollup = BandRollup(
        bucket_start=datetime(2026, 9, 23, 12, tzinfo=UTC),
        band="20m",
        mode="FT8",
        observation_count=10,
        unique_sender_count=4,
        unique_receiver_count=5,
        snr_sample_count=2,
        snr_min_db=-15,
        snr_max_db=-5,
        snr_avg_db=-10.0,
    )

    with pytest.raises(
        ValueError,
        match="Band activity statistics require a single rollup bucket",
    ):
        service.calculate_band_statistics(
            rollups=[rollup, rollup],
            baseline_counts=[10, 20],
            expected_baseline_bucket_count=2,
        )


def test_calculate_station_statistics_across_multiple_buckets() -> None:
    service = StatisticsService(Mock(spec=Session))

    rollups = [
        StationRollup(
            bucket_start=datetime(2026, 9, 23, 12, tzinfo=UTC),
            station_id=1,
            callsign="KK7QEA",
            direction="sender",
            observation_count=10,
            unique_counterparty_count=6,
            snr_sample_count=5,
            snr_min_db=-18,
            snr_max_db=-4,
            snr_avg_db=-10.0,
        ),
        StationRollup(
            bucket_start=datetime(2026, 9, 23, 13, tzinfo=UTC),
            station_id=1,
            callsign="KK7QEA",
            direction="receiver",
            observation_count=20,
            unique_counterparty_count=12,
            snr_sample_count=5,
            snr_min_db=-12,
            snr_max_db=6,
            snr_avg_db=0.0,
        ),
    ]

    result = service.calculate_station_statistics(rollups=rollups)

    assert result.activity.sender_activity == 10
    assert result.activity.receiver_activity == 20
    assert result.activity.total_station_activity == 30

    assert result.signal_quality.snr_sample_count == 10
    assert result.signal_quality.snr_coverage == pytest.approx(10 / 30)
    assert result.signal_quality.average_snr_db == pytest.approx(-5.0)
    assert result.signal_quality.minimum_snr_db == -18
    assert result.signal_quality.maximum_snr_db == 6


def test_get_hourly_baseline_window() -> None:
    bucket_start = datetime(2026, 9, 23, 12, tzinfo=UTC)

    start_time, end_time, bucket_count = get_baseline_window(
        bucket_start=bucket_start,
        resolution="hour",
    )

    assert start_time == datetime(2026, 9, 22, 12, tzinfo=UTC)
    assert end_time == bucket_start
    assert bucket_count == 24


def test_get_daily_baseline_window() -> None:
    bucket_start = datetime(2026, 9, 23, tzinfo=UTC)

    start_time, end_time, bucket_count = get_baseline_window(
        bucket_start=bucket_start,
        resolution="day",
    )

    assert start_time == datetime(2026, 9, 16, tzinfo=UTC)
    assert end_time == bucket_start
    assert bucket_count == 7


def test_get_band_baseline_counts() -> None:
    service = StatisticsService(Mock(spec=Session))
    bucket_start = datetime(2026, 9, 23, 12, tzinfo=UTC)

    rollups = [
        BandRollup(
            bucket_start=datetime(2026, 9, 23, 9, tzinfo=UTC),
            band="20m",
            mode="FT8",
            observation_count=40,
            unique_sender_count=10,
            unique_receiver_count=12,
            snr_sample_count=20,
            snr_min_db=-20,
            snr_max_db=5,
            snr_avg_db=-8.0,
        ),
        BandRollup(
            bucket_start=datetime(2026, 9, 23, 10, tzinfo=UTC),
            band="20m",
            mode="FT8",
            observation_count=60,
            unique_sender_count=14,
            unique_receiver_count=16,
            snr_sample_count=30,
            snr_min_db=-18,
            snr_max_db=7,
            snr_avg_db=-6.0,
        ),
    ]

    with patch.object(
        service,
        "get_band_rollups",
        return_value=rollups,
    ) as get_band_rollups:
        counts, expected_bucket_count = service.get_band_baseline_counts(
            bucket_start=bucket_start,
            resolution="hour",
            band="20m",
            mode="FT8",
        )

    assert counts == [40, 60]
    assert expected_bucket_count == 24

    get_band_rollups.assert_called_once_with(
        start_time=datetime(2026, 9, 22, 12, tzinfo=UTC),
        end_time=bucket_start,
        resolution="hour",
        band="20m",
        mode="FT8",
    )


def test_get_band_statistics_uses_rollup_and_baseline_data() -> None:
    service = StatisticsService(Mock(spec=Session))
    bucket_start = datetime(2026, 9, 23, 12, tzinfo=UTC)
    bucket_end = datetime(2026, 9, 23, 13, tzinfo=UTC)

    rollup = BandRollup(
        bucket_start=bucket_start,
        band="20m",
        mode="FT8",
        observation_count=120,
        unique_sender_count=30,
        unique_receiver_count=40,
        snr_sample_count=60,
        snr_min_db=-24,
        snr_max_db=8,
        snr_avg_db=-7.5,
    )

    with (
        patch.object(
            service,
            "get_band_rollups",
            return_value=[rollup],
        ) as get_band_rollups,
        patch.object(
            service,
            "get_band_baseline_counts",
            return_value=([40, 60, 80], 3),
        ) as get_band_baseline_counts,
    ):
        result = service.get_band_statistics(
            bucket_start=bucket_start,
            bucket_end=bucket_end,
            resolution="hour",
            band="20m",
            mode="FT8",
        )

    assert result.activity.observation_count == 120
    assert result.activity.baseline_observation_count == pytest.approx(60.0)
    assert result.activity.opening_strength == pytest.approx(2.0)
    assert result.signal_quality.average_snr_db == pytest.approx(-7.5)

    get_band_rollups.assert_called_once_with(
        start_time=bucket_start,
        end_time=bucket_end,
        resolution="hour",
        band="20m",
        mode="FT8",
    )

    get_band_baseline_counts.assert_called_once_with(
        bucket_start=bucket_start,
        resolution="hour",
        band="20m",
        mode="FT8",
    )


def test_get_band_statistics_returns_cached_result() -> None:
    cache = Mock(spec=StatisticsCache)
    cache.get.return_value = {
        "activity": {
            "observation_count": 120,
            "active_station_count": 70,
            "baseline_observation_count": 60.0,
            "opening_strength": 2.0,
        },
        "signal_quality": {
            "snr_sample_count": 60,
            "snr_coverage": 0.5,
            "average_snr_db": -7.5,
            "minimum_snr_db": -24,
            "maximum_snr_db": 8,
        },
    }

    service = StatisticsService(
        Mock(spec=Session),
        cache=cache,
    )

    bucket_start = datetime(2026, 9, 23, 12, tzinfo=UTC)
    bucket_end = datetime(2026, 9, 23, 13, tzinfo=UTC)

    result = service.get_band_statistics(
        bucket_start=bucket_start,
        bucket_end=bucket_end,
        resolution="hour",
        band="20m",
        mode="FT8",
    )

    assert result.activity.observation_count == 120
    assert result.activity.opening_strength == pytest.approx(2.0)
    assert result.signal_quality.average_snr_db == pytest.approx(-7.5)

    cache.get.assert_called_once()
    cache.set.assert_not_called()


def test_get_band_statistics_caches_computed_result() -> None:
    cache = Mock(spec=StatisticsCache)
    cache.get.return_value = None

    service = StatisticsService(
        Mock(spec=Session),
        cache=cache,
    )

    bucket_start = datetime(2026, 9, 23, 12, tzinfo=UTC)
    bucket_end = datetime(2026, 9, 23, 13, tzinfo=UTC)

    rollup = BandRollup(
        bucket_start=bucket_start,
        band="20m",
        mode="FT8",
        observation_count=120,
        unique_sender_count=30,
        unique_receiver_count=40,
        snr_sample_count=60,
        snr_min_db=-24,
        snr_max_db=8,
        snr_avg_db=-7.5,
    )

    with (
        patch.object(
            service,
            "get_band_rollups",
            return_value=[rollup],
        ),
        patch.object(
            service,
            "get_band_baseline_counts",
            return_value=([40, 60, 80], 3),
        ),
    ):
        result = service.get_band_statistics(
            bucket_start=bucket_start,
            bucket_end=bucket_end,
            resolution="hour",
            band="20m",
            mode="FT8",
        )

    assert result.activity.opening_strength == pytest.approx(2.0)

    cache.get.assert_called_once()
    cache.set.assert_called_once()

    cached_value = cache.set.call_args.args[1]

    assert cached_value["activity"]["observation_count"] == 120
    assert cached_value["activity"]["opening_strength"] == pytest.approx(2.0)
    assert cached_value["signal_quality"]["average_snr_db"] == pytest.approx(-7.5)


def test_get_band_statistics_recomputes_malformed_cached_result() -> None:
    cache = Mock(spec=StatisticsCache)
    cache.get.return_value = {"unexpected": "data"}

    service = StatisticsService(
        Mock(spec=Session),
        cache=cache,
    )

    bucket_start = datetime(2026, 9, 23, 12, tzinfo=UTC)
    bucket_end = datetime(2026, 9, 23, 13, tzinfo=UTC)

    rollup = BandRollup(
        bucket_start=bucket_start,
        band="20m",
        mode="FT8",
        observation_count=120,
        unique_sender_count=30,
        unique_receiver_count=40,
        snr_sample_count=60,
        snr_min_db=-24,
        snr_max_db=8,
        snr_avg_db=-7.5,
    )

    with (
        patch.object(
            service,
            "get_band_rollups",
            return_value=[rollup],
        ),
        patch.object(
            service,
            "get_band_baseline_counts",
            return_value=([40, 60, 80], 3),
        ),
    ):
        result = service.get_band_statistics(
            bucket_start=bucket_start,
            bucket_end=bucket_end,
            resolution="hour",
            band="20m",
            mode="FT8",
        )

    assert result.activity.opening_strength == pytest.approx(2.0)
    assert result.signal_quality.average_snr_db == pytest.approx(-7.5)

    cache.get.assert_called_once()
    cache.set.assert_called_once()


def test_calculate_solar_correlations_pairs_matching_buckets() -> None:
    service = StatisticsService(Mock())

    first_bucket = datetime(2026, 9, 23, 12, tzinfo=UTC)
    second_bucket = datetime(2026, 9, 23, 13, tzinfo=UTC)

    band_rollups = [
        BandRollup(
            bucket_start=first_bucket,
            band="20m",
            mode="FT8",
            observation_count=100,
            unique_sender_count=20,
            unique_receiver_count=25,
            snr_sample_count=80,
            snr_min_db=-20,
            snr_max_db=5,
            snr_avg_db=-10.0,
        ),
        BandRollup(
            bucket_start=second_bucket,
            band="20m",
            mode="FT8",
            observation_count=200,
            unique_sender_count=30,
            unique_receiver_count=35,
            snr_sample_count=160,
            snr_min_db=-18,
            snr_max_db=8,
            snr_avg_db=-5.0,
        ),
    ]

    solar_rollups = [
        SolarRollup(
            bucket_start=first_bucket,
            average_value=100.0,
        ),
        SolarRollup(
            bucket_start=second_bucket,
            average_value=200.0,
        ),
    ]

    result = service.calculate_solar_correlations(
        band_rollups=band_rollups,
        solar_rollups=solar_rollups,
    )

    assert result.activity.correlation == pytest.approx(1.0)
    assert result.activity.sample_count == 2
    assert result.signal_quality.correlation == pytest.approx(1.0)
    assert result.signal_quality.sample_count == 2


def test_calculate_solar_correlations_excludes_unmatched_buckets() -> None:
    service = StatisticsService(Mock())

    first_bucket = datetime(2026, 9, 23, 12, tzinfo=UTC)
    second_bucket = datetime(2026, 9, 23, 13, tzinfo=UTC)

    band_rollups = [
        BandRollup(
            bucket_start=first_bucket,
            band="20m",
            mode="FT8",
            observation_count=100,
            unique_sender_count=20,
            unique_receiver_count=25,
            snr_sample_count=80,
            snr_min_db=-20,
            snr_max_db=5,
            snr_avg_db=-10.0,
        ),
    ]

    solar_rollups = [
        SolarRollup(
            bucket_start=first_bucket,
            average_value=100.0,
        ),
        SolarRollup(
            bucket_start=second_bucket,
            average_value=200.0,
        ),
    ]

    result = service.calculate_solar_correlations(
        band_rollups=band_rollups,
        solar_rollups=solar_rollups,
    )

    assert result.activity.correlation is None
    assert result.activity.sample_count == 1
    assert result.signal_quality.correlation is None
    assert result.signal_quality.sample_count == 1


def test_calculate_solar_correlations_combines_radio_rows_in_same_bucket() -> None:
    bucket_start = datetime(2026, 9, 23, 12, tzinfo=UTC)

    band_rollups = [
        BandRollup(
            bucket_start=bucket_start,
            band="20m",
            mode="FT8",
            observation_count=10,
            unique_sender_count=5,
            unique_receiver_count=5,
            snr_sample_count=10,
            snr_min_db=-20,
            snr_max_db=-5,
            snr_avg_db=-10.0,
        ),
        BandRollup(
            bucket_start=bucket_start,
            band="40m",
            mode="FT8",
            observation_count=20,
            unique_sender_count=8,
            unique_receiver_count=9,
            snr_sample_count=20,
            snr_min_db=-18,
            snr_max_db=-3,
            snr_avg_db=-5.0,
        ),
    ]

    solar_rollups = [
        SolarRollup(
            bucket_start=bucket_start,
            average_value=3.0,
        ),
    ]

    service = StatisticsService(Mock())

    result = service.calculate_solar_correlations(
        band_rollups=band_rollups,
        solar_rollups=solar_rollups,
    )

    assert result.activity.sample_count == 1
    assert result.signal_quality.sample_count == 1


def _band_rollup(bucket: datetime, band: str, count: int, snr: float | None = None) -> BandRollup:
    return BandRollup(
        bucket_start=bucket,
        band=band,
        mode="FT8",
        observation_count=count,
        unique_sender_count=1,
        unique_receiver_count=1,
        snr_sample_count=count if snr is not None else 0,
        snr_min_db=None,
        snr_max_db=None,
        snr_avg_db=snr,
    )


def _in_memory_rollups(service: StatisticsService, rows: list[BandRollup]) -> None:
    def get_band_rollups(
        *,
        start_time: datetime,
        end_time: datetime,
        resolution: str,
        band: str | None = None,
        mode: str | None = None,
    ) -> list[BandRollup]:
        return sorted(
            (
                row
                for row in rows
                if start_time <= row.bucket_start < end_time
                and band in (None, row.band)
                and mode in (None, row.mode)
            ),
            key=lambda row: (row.bucket_start, row.band, row.mode),
        )

    service.get_band_rollups = get_band_rollups  # type: ignore[method-assign]


@pytest.mark.parametrize("band", [None, "20m"])
def test_band_statistics_series_matches_per_bucket_statistics(band: str | None) -> None:
    service = StatisticsService(Mock(spec=Session))
    start = datetime(2026, 9, 23, tzinfo=UTC)
    rows = [
        _band_rollup(
            start + timedelta(hours=offset), name, 40 + offset * (2 if name == "20m" else 1)
        )
        for offset in range(-30, 30)
        for name in ("20m", "40m")
        # Gaps: the baseline must count missing buckets as zero, as before.
        if offset % 7 != 0
    ]
    _in_memory_rollups(service, rows)
    end = start + timedelta(hours=12)

    series = service.get_band_statistics_series(
        start_time=start, end_time=end, resolution="hour", band=band
    )

    expected = [
        service.get_band_statistics(
            bucket_start=rollup.bucket_start,
            bucket_end=rollup.bucket_start + timedelta(hours=1),
            resolution="hour",
            band=rollup.band,
            mode=rollup.mode,
        )
        for rollup, _ in series
    ]
    assert [statistics for _, statistics in series] == expected
    assert len(series) == (10 if band else 20)
    assert all(start <= rollup.bucket_start < end for rollup, _ in series)
    assert all(
        statistics.activity.baseline_observation_count is not None for _, statistics in series
    )


def test_band_statistics_series_is_empty_without_rollups() -> None:
    service = StatisticsService(Mock(spec=Session))
    _in_memory_rollups(service, [])

    assert (
        service.get_band_statistics_series(
            start_time=datetime(2026, 9, 23, tzinfo=UTC),
            end_time=datetime(2026, 9, 24, tzinfo=UTC),
            resolution="day",
        )
        == []
    )


def test_calculate_solar_correlations_lists_paired_points_oldest_first() -> None:
    service = StatisticsService(Mock())
    first = datetime(2026, 9, 23, 12, tzinfo=UTC)
    second = first + timedelta(hours=1)
    unmatched = first + timedelta(hours=2)

    result = service.calculate_solar_correlations(
        band_rollups=[
            _band_rollup(second, "20m", 30, snr=-6.0),
            _band_rollup(second, "40m", 10, snr=-10.0),
            _band_rollup(first, "20m", 20),
            _band_rollup(unmatched, "20m", 5, snr=-1.0),
        ],
        solar_rollups=[
            SolarRollup(bucket_start=first, average_value=2.0),
            SolarRollup(bucket_start=second, average_value=3.0),
        ],
    )

    assert [
        (p.bucket_start, p.solar_value, p.observation_count, p.average_snr_db)
        for p in result.points
    ] == [
        (first, 2.0, 20, None),
        (second, 3.0, 40, pytest.approx(-7.0)),
    ]
    assert result.activity.sample_count == len(result.points)
