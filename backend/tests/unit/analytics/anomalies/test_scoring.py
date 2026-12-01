import math
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.analytics.anomalies.config import DEFAULT_SCORING_CONFIG, MetricSpec, SeverityBand
from app.analytics.anomalies.detection import _kp_by_bucket
from app.analytics.anomalies.models import (
    AnomalyCandidate,
    AnomalyType,
    BaselineMethod,
    BaselineQuality,
    BaselineSnapshot,
    DimensionKey,
    Direction,
    Severity,
    SolarContext,
)
from app.analytics.anomalies.robust import MAD_CONSISTENCY
from app.analytics.anomalies.scoring import (
    build_evidence,
    composite_score,
    meets_persist_threshold,
    score_dimension,
    score_solar,
    severity_for,
    solar_context,
    storm_level,
)

CONFIG = DEFAULT_SCORING_CONFIG
BAND = DimensionKey.band("20m", "FT8")
STATION = DimensionKey.station("K1ABC", "receiver")
BUCKET = datetime(2026, 11, 20, 14, tzinfo=UTC)
SPECS = {spec.name: spec for spec in CONFIG.baseline.band_metrics}
STATION_SPECS = {spec.name: spec for spec in CONFIG.baseline.station_metrics}


def _snap(
    metric: str,
    *,
    center: float = math.log1p(100),
    scale: float = 0.5,
    quality: BaselineQuality = BaselineQuality.SUFFICIENT,
    dimension: DimensionKey = BAND,
) -> BaselineSnapshot:
    spec = {**SPECS, **STATION_SPECS}[metric]
    return BaselineSnapshot(
        dimension=dimension,
        metric=metric,
        resolution="hour",
        slot=14,
        as_of=datetime(2026, 11, 20, tzinfo=UTC),
        method=BaselineMethod.SEASONAL_MEDIAN_MAD,
        quality=quality,
        sample_count=28,
        transform=spec.transform,
        center=center,
        scale=scale,
        mad=scale,
        expected_value=math.expm1(center) if spec.transform == "log1p" else center,
        cohort_start=None,
        cohort_end=None,
        baseline_version=CONFIG.baseline.version,
    )


def _z_value(z: float, *, center: float = math.log1p(100), scale: float = 0.5) -> float:
    """Model-space value that produces robust z = ``z``."""

    return center + z * scale / MAD_CONSISTENCY


COUNTS = ("observation_count", "unique_sender_count", "unique_receiver_count")


def _score(
    z_by_metric: Mapping[str, float | None],
    *,
    snapshots: dict[str, BaselineSnapshot] | None = None,
    solar: SolarContext | None = None,
    ingestion_ratio: float | None = None,
) -> AnomalyCandidate | None:
    snaps = snapshots or {m: _snap(m) for m in COUNTS} | {
        "snr_avg_db": _snap("snr_avg_db", center=-10.0, scale=2.0)
    }
    actuals = {
        metric: None
        if z is None
        else _z_value(z, center=snaps[metric].center or 0.0, scale=snaps[metric].scale or 1.0)
        for metric, z in z_by_metric.items()
    }
    return score_dimension(
        dimension=BAND,
        resolution="hour",
        bucket_start=BUCKET,
        bucket_end=BUCKET + timedelta(hours=1),
        actuals=actuals,
        snapshots=snaps,
        specs=SPECS,
        config=CONFIG,
        solar=solar,
        ingestion_ratio=ingestion_ratio,
    )


def test_evidence_caps_magnitude_and_reports_natural_units() -> None:
    spec: MetricSpec = SPECS["observation_count"]
    snapshot = _snap("observation_count")

    high = build_evidence(snapshot, _z_value(12.0), spec=spec, weight=1.0, z_cap=6.0)
    low = build_evidence(snapshot, _z_value(-3.0), spec=spec, weight=1.0, z_cap=6.0)

    assert high.robust_z == pytest.approx(12.0)
    assert high.magnitude == 1.0
    assert high.direction is Direction.HIGH
    assert high.expected_value == pytest.approx(100)
    assert high.actual_value > 100
    assert low.magnitude == pytest.approx(0.5)
    assert low.direction is Direction.LOW


def test_evidence_requires_usable_baseline() -> None:
    with pytest.raises(ValueError):
        build_evidence(
            _snap("observation_count", quality=BaselineQuality.SPARSE),
            1.0,
            spec=SPECS["observation_count"],
            weight=1.0,
            z_cap=6.0,
        )


def test_composite_is_weighted_mean_and_handles_no_weight() -> None:
    spec = SPECS["observation_count"]
    strong = build_evidence(
        _snap("observation_count"), _z_value(6.0), spec=spec, weight=1.0, z_cap=6.0
    )
    calm = replace(strong, magnitude=0.0, weight=0.5)

    assert composite_score([strong, calm]) == pytest.approx(1.0 / 1.5)
    assert composite_score([]) == 0.0


def test_severity_rises_with_score_and_requires_agreement() -> None:
    assert severity_for(0.2, 3, CONFIG) is None
    assert severity_for(0.4, 1, CONFIG) is Severity.INFO
    assert severity_for(0.55, 1, CONFIG) is Severity.MINOR
    assert severity_for(0.7, 1, CONFIG) is Severity.MINOR  # major needs 2 signals
    assert severity_for(0.7, 2, CONFIG) is Severity.MAJOR
    assert severity_for(0.9, 2, CONFIG) is Severity.MAJOR  # critical needs 3
    assert severity_for(0.9, 3, CONFIG) is Severity.CRITICAL

    ranks = [
        (severity_for(score / 100, 4, CONFIG) or Severity.INFO).rank for score in range(35, 101)
    ]
    assert ranks == sorted(ranks)


def test_no_signal_means_no_event() -> None:
    assert _score({m: 2.5 for m in COUNTS} | {"snr_avg_db": 0.0}) is None


def test_broad_opening_is_a_major_propagation_event_with_evidence() -> None:
    candidate = _score({m: 7.0 for m in COUNTS} | {"snr_avg_db": 1.0})

    assert candidate is not None
    assert candidate.anomaly_type is AnomalyType.PROPAGATION
    assert candidate.direction is Direction.HIGH
    assert candidate.primary_metric == "observation_count"
    assert candidate.robust_z == pytest.approx(7.0)
    assert candidate.severity is Severity.CRITICAL
    assert candidate.subtype is None
    evidence = candidate.evidence
    assert evidence["agreeing_signals"] == 3
    assert {s["metric"] for s in evidence["signals"]} == {*COUNTS, "snr_avg_db"}
    assert "above the expected" in evidence["explanation"]
    assert candidate.detector_version == CONFIG.version
    assert candidate.baseline_version == CONFIG.baseline.version


def test_unusable_or_missing_metrics_are_excluded_not_treated_as_normal() -> None:
    snaps = {m: _snap(m) for m in COUNTS}
    snaps["unique_receiver_count"] = _snap("unique_receiver_count", quality=BaselineQuality.SPARSE)

    candidate = _score(
        {"observation_count": 6.0, "unique_sender_count": None, "unique_receiver_count": 9.0},
        snapshots=snaps,
    )

    assert candidate is not None
    # Only observation_count is scored, so the composite is its full magnitude.
    assert candidate.score == pytest.approx(1.0)
    assert candidate.evidence["excluded"] == [
        {"metric": "unique_sender_count", "reason": "missing_value"},
        {"metric": "unique_receiver_count", "reason": "baseline_sparse"},
        {"metric": "snr_avg_db", "reason": "no_baseline"},
    ]


def test_low_events_are_suppressed_when_ingestion_looks_broken() -> None:
    drop = {m: -6.0 for m in COUNTS}

    assert _score(drop, ingestion_ratio=0.1) is None
    assert _score(drop, ingestion_ratio=0.8) is not None
    assert _score(drop) is not None  # no ratio available: no gate
    # Surges are never suppressed by the ingestion gate.
    assert _score({m: 6.0 for m in COUNTS}, ingestion_ratio=0.1) is not None


def test_storm_marks_mixed_subtype_as_correlation() -> None:
    candidate = _score({m: 6.0 for m in COUNTS}, solar=solar_context(7.3, CONFIG))

    assert candidate is not None
    assert candidate.subtype == "mixed"
    assert candidate.evidence["solar"] == {"kp_max": 7.3, "storm_level": "G3"}
    assert "correlation, not cause" in candidate.evidence["explanation"]

    quiet = _score({m: 6.0 for m in COUNTS}, solar=solar_context(2.0, CONFIG))
    assert quiet is not None and quiet.subtype is None


def test_station_events_and_persist_thresholds() -> None:
    snaps = {m: _snap(m, dimension=STATION) for m in STATION_SPECS if m != "snr_avg_db"}
    candidate = score_dimension(
        dimension=STATION,
        resolution="hour",
        bucket_start=BUCKET,
        bucket_end=BUCKET + timedelta(hours=1),
        actuals={"observation_count": _z_value(4.5), "unique_counterparty_count": _z_value(0.0)},
        snapshots=snaps,
        specs=STATION_SPECS,
        config=CONFIG,
    )

    assert candidate is not None
    assert candidate.anomaly_type is AnomalyType.STATION
    assert candidate.severity is Severity.INFO
    assert not meets_persist_threshold(candidate, CONFIG)  # stations store minor+
    assert meets_persist_threshold(replace(candidate, severity=Severity.MINOR), CONFIG)
    band_info = replace(candidate, dimension=BAND)
    assert meets_persist_threshold(band_info, CONFIG)


def test_storm_levels_follow_noaa_g_scale() -> None:
    assert storm_level(4.67, CONFIG) is None
    assert storm_level(5.0, CONFIG) == "G1"
    assert storm_level(8.33, CONFIG) == "G4"
    assert storm_level(9.0, CONFIG) == "G5"
    assert solar_context(None, CONFIG) is None


@pytest.mark.parametrize(
    ("kp", "severity"),
    [(5.33, Severity.MINOR), (7.0, Severity.MAJOR), (8.0, Severity.CRITICAL)],
)
def test_solar_events_use_domain_thresholds(kp: float, severity: Severity) -> None:
    candidate = score_solar(
        resolution="hour",
        bucket_start=BUCKET,
        bucket_end=BUCKET + timedelta(hours=1),
        kp_max=kp,
        config=CONFIG,
    )

    assert candidate is not None
    assert candidate.anomaly_type is AnomalyType.SOLAR
    assert candidate.severity is severity
    assert candidate.dimension.serialize() == "observation_type=kp_index"
    assert candidate.robust_z is None


@pytest.mark.parametrize("kp", [4.0, None])
def test_no_solar_event_below_storm_level(kp: float | None) -> None:
    candidate = score_solar(
        resolution="hour", bucket_start=BUCKET, bucket_end=BUCKET, kp_max=kp, config=CONFIG
    )

    assert candidate is None


def test_scoring_version_tracks_baseline_and_thresholds() -> None:
    stricter = replace(
        CONFIG, severity_bands=(SeverityBand("info", 0.4), *CONFIG.severity_bands[1:])
    )
    rebased = replace(CONFIG, baseline=replace(CONFIG.baseline, station_limit=10))

    assert CONFIG.version.startswith("composite-v1.")
    assert len({CONFIG.version, stricter.version, rebased.version}) == 3


def test_kp_peak_per_bucket() -> None:
    readings = [
        (BUCKET + timedelta(minutes=5), 4.0),
        (BUCKET + timedelta(minutes=50), 6.33),
        (BUCKET + timedelta(hours=1, minutes=1), 3.0),
    ]

    assert _kp_by_bucket(readings, "hour") == {
        BUCKET: 6.33,
        BUCKET + timedelta(hours=1): 3.0,
    }
    assert _kp_by_bucket(readings, "day") == {datetime(2026, 11, 20, tzinfo=UTC): 6.33}
