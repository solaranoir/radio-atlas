"""Pure anomaly scoring: evidence, composite score, severity and class.

Stage B of Anomaly_Detection.md section 6.1. Inputs are baseline snapshots
and actual bucket values in model space; output is an explainable
``AnomalyCandidate`` (or ``None``). No database access, no clock.

Rules:

* Only usable baselines (sufficient/degenerate) produce evidence; sparse and
  insufficient ones are recorded as excluded, never treated as normal.
* component = min(|z|, cap) / cap; score = weighted mean over scored metrics.
* An event needs at least one signal (|z| >= ``signal_z``). The primary
  metric is the signal with the largest weighted component.
* Severity is the highest configured band whose score and number of
  agreeing signals (same direction as the primary) are both met.
* "low" radio events are suppressed when total band activity in the bucket
  is far below expected, because that pattern is an ingestion fault, not
  propagation (section 11).
* Solar context marks correlation (subtype "mixed"), never causation.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from app.analytics.anomalies.baseline import from_model_space
from app.analytics.anomalies.config import MetricSpec, ScoringConfig
from app.analytics.anomalies.models import (
    AnomalyCandidate,
    AnomalyType,
    BaselineSnapshot,
    DimensionKey,
    Direction,
    Resolution,
    Severity,
    SignalEvidence,
    SolarContext,
)
from app.analytics.anomalies.robust import modified_z_score

KP_OBSERVATION_TYPE = "kp_index"


def build_evidence(
    snapshot: BaselineSnapshot,
    actual: float,
    *,
    spec: MetricSpec,
    weight: float,
    z_cap: float,
) -> SignalEvidence:
    """Evidence for one metric; ``actual`` is in model space."""

    if not snapshot.is_usable or snapshot.center is None or snapshot.scale is None:
        raise ValueError("Evidence requires a usable baseline")
    z = modified_z_score(actual, center=snapshot.center, scale=snapshot.scale)
    return SignalEvidence(
        metric=spec.name,
        actual_value=from_model_space(actual, spec),
        expected_value=snapshot.expected_value or 0.0,
        robust_z=z,
        magnitude=min(abs(z), z_cap) / z_cap,
        direction=Direction.HIGH if z >= 0 else Direction.LOW,
        weight=weight,
        baseline_quality=snapshot.quality.value,
        baseline_method=snapshot.method.value,
        center=snapshot.center,
        scale=snapshot.scale,
        sample_count=snapshot.sample_count,
    )


def composite_score(evidence: list[SignalEvidence]) -> float:
    total_weight = sum(e.weight for e in evidence)
    if total_weight <= 0:
        return 0.0
    return sum(e.weight * e.magnitude for e in evidence) / total_weight


def severity_for(score: float, agreeing: int, config: ScoringConfig) -> Severity | None:
    chosen: Severity | None = None
    for band in config.severity_bands:
        if score >= band.min_score and agreeing >= band.min_agreeing_signals:
            chosen = Severity(band.severity)
    return chosen


def storm_level(kp_max: float, config: ScoringConfig) -> str | None:
    level: str | None = None
    for threshold, name in config.kp_storm_levels:
        if kp_max >= threshold:
            level = name
    return level


def solar_context(kp_max: float | None, config: ScoringConfig) -> SolarContext | None:
    if kp_max is None:
        return None
    return SolarContext(kp_max=kp_max, storm_level=storm_level(kp_max, config))


def meets_persist_threshold(candidate: AnomalyCandidate, config: ScoringConfig) -> bool:
    minimum = dict(config.persist_min_severity).get(candidate.dimension.dimension_type)
    if minimum is None:
        return False
    return candidate.severity.rank >= Severity(minimum).rank


def score_dimension(
    *,
    dimension: DimensionKey,
    resolution: Resolution,
    bucket_start: datetime,
    bucket_end: datetime,
    actuals: Mapping[str, float | None],
    snapshots: Mapping[str, BaselineSnapshot],
    specs: Mapping[str, MetricSpec],
    config: ScoringConfig,
    solar: SolarContext | None = None,
    ingestion_ratio: float | None = None,
) -> AnomalyCandidate | None:
    evidence: list[SignalEvidence] = []
    excluded: list[dict[str, Any]] = []

    for metric, weight in config.weights_for(dimension.dimension_type).items():
        snapshot = snapshots.get(metric)
        actual = actuals.get(metric)
        if snapshot is None:
            excluded.append({"metric": metric, "reason": "no_baseline"})
        elif not snapshot.is_usable:
            excluded.append({"metric": metric, "reason": f"baseline_{snapshot.quality.value}"})
        elif actual is None:
            excluded.append({"metric": metric, "reason": "missing_value"})
        else:
            evidence.append(
                build_evidence(
                    snapshot, actual, spec=specs[metric], weight=weight, z_cap=config.z_cap
                )
            )

    signals = [e for e in evidence if abs(e.robust_z) >= config.signal_z]
    if not signals:
        return None

    primary = max(signals, key=lambda e: (e.weight * e.magnitude, e.metric))
    if (
        primary.direction is Direction.LOW
        and ingestion_ratio is not None
        and ingestion_ratio < config.ingestion_health_min_ratio
    ):
        return None

    agreeing = sum(1 for e in signals if e.direction is primary.direction)
    score = composite_score(evidence)
    severity = severity_for(score, agreeing, config)
    if severity is None:
        return None

    mixed = solar is not None and solar.storm_level is not None
    return AnomalyCandidate(
        dimension=dimension,
        resolution=resolution,
        bucket_start=bucket_start,
        bucket_end=bucket_end,
        anomaly_type=(
            AnomalyType.PROPAGATION if dimension.dimension_type == "band" else AnomalyType.STATION
        ),
        subtype="mixed" if mixed else None,
        severity=severity,
        score=round(score, 6),
        primary_metric=primary.metric,
        direction=primary.direction,
        robust_z=round(primary.robust_z, 6),
        detector_version=config.version,
        baseline_version=config.baseline.version,
        evidence={
            "signals": [e.to_json() for e in evidence],
            "excluded": excluded,
            "agreeing_signals": agreeing,
            "solar": solar.to_json() if solar else None,
            "ingestion_ratio": None if ingestion_ratio is None else round(ingestion_ratio, 4),
            "baseline_as_of": _baseline_as_of(snapshots),
            "explanation": _explain(primary, agreeing, mixed),
        },
    )


def score_solar(
    *,
    resolution: Resolution,
    bucket_start: datetime,
    bucket_end: datetime,
    kp_max: float | None,
    config: ScoringConfig,
) -> AnomalyCandidate | None:
    """Domain-threshold solar event from the NOAA G-scale (no learned baseline)."""

    context = solar_context(kp_max, config)
    if context is None or context.storm_level is None:
        return None
    severity = Severity(dict(config.storm_severity)[context.storm_level])
    return AnomalyCandidate(
        dimension=DimensionKey.solar(KP_OBSERVATION_TYPE),
        resolution=resolution,
        bucket_start=bucket_start,
        bucket_end=bucket_end,
        anomaly_type=AnomalyType.SOLAR,
        severity=severity,
        score=round(min(context.kp_max / 9.0, 1.0), 6),
        primary_metric=KP_OBSERVATION_TYPE,
        direction=Direction.HIGH,
        robust_z=None,
        detector_version=config.version,
        baseline_version=config.baseline.version,
        evidence={
            "signals": [],
            "excluded": [],
            "solar": context.to_json(),
            "threshold_name": f"noaa_{context.storm_level.lower()}",
            "explanation": (
                f"Geomagnetic storm level {context.storm_level} (Kp {context.kp_max:g})."
            ),
        },
    )


def _baseline_as_of(snapshots: Mapping[str, BaselineSnapshot]) -> str | None:
    dates = sorted({s.as_of.isoformat() for s in snapshots.values()})
    return dates[-1] if dates else None


def _explain(primary: SignalEvidence, agreeing: int, mixed: bool) -> str:
    word = "above" if primary.direction is Direction.HIGH else "below"
    text = (
        f"{primary.metric} was {primary.actual_value:.4g}, {word} the expected "
        f"{primary.expected_value:.4g} (robust z {primary.robust_z:+.1f})"
    )
    if agreeing > 1:
        text += f"; {agreeing} metrics moved the same way"
    if mixed:
        text += "; a geomagnetic storm was in progress (correlation, not cause)"
    return text + "."
