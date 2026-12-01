"""Domain types for anomaly baselines (Story 5.2).

A baseline snapshot answers "what is normal for this dimension, metric and
seasonal slot, using only data before ``as_of``?". Values are held in the
metric's model space (``log1p`` for counts) because that is the space the
robust Z-score is computed in; ``expected_value`` is the center converted back
to natural units for display.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

Resolution = Literal["hour", "day"]
DimensionType = Literal["band", "station", "solar"]


class BaselineMethod(StrEnum):
    # Same UTC hour (hourly) or same weekday (daily) on earlier days/weeks.
    SEASONAL_MEDIAN_MAD = "seasonal_median_mad"
    # Every recent bucket regardless of slot: a level estimate with no
    # diurnal/weekly shape, used when the seasonal cohort is too small.
    FALLBACK_RECENT_MEDIAN_MAD = "fallback_recent_median_mad"
    # Neither cohort had enough samples; no usable expectation.
    NONE = "none"


class BaselineQuality(StrEnum):
    # Seasonal cohort with enough samples, real spread and real activity.
    SUFFICIENT = "sufficient"
    # Usable only as context: fallback cohort, or so little activity that a
    # handful of spots would look extreme. Scoring should not raise alerts.
    SPARSE = "sparse"
    # Enough samples but (almost) no spread; the scale is the configured
    # floor, not an observed MAD.
    DEGENERATE = "degenerate"
    # Too few samples for any method.
    INSUFFICIENT = "insufficient"


@dataclass(frozen=True, order=True)
class DimensionKey:
    """A baseline subject: a band/mode series or a station/direction series."""

    dimension_type: DimensionType
    primary: str  # band or callsign
    secondary: str  # mode or direction

    def serialize(self) -> str:
        """Stable string key used for storage and joins."""

        if self.dimension_type == "band":
            return f"band={self.primary}|mode={self.secondary}"
        if self.dimension_type == "solar":
            return f"observation_type={self.primary}"
        return f"callsign={self.primary}|direction={self.secondary}"

    @classmethod
    def parse(cls, dimension_type: str, key: str) -> "DimensionKey":
        """Inverse of ``serialize``."""

        parts = dict(part.split("=", 1) for part in key.split("|"))
        if dimension_type == "band":
            return cls.band(parts["band"], parts["mode"])
        if dimension_type == "station":
            return cls.station(parts["callsign"], parts["direction"])
        if dimension_type == "solar":
            return cls.solar(parts["observation_type"])
        raise ValueError(f"Unknown dimension type: {dimension_type}")

    @classmethod
    def band(cls, band: str, mode: str) -> "DimensionKey":
        return cls("band", band, mode)

    @classmethod
    def station(cls, callsign: str, direction: str) -> "DimensionKey":
        return cls("station", callsign, direction)

    @classmethod
    def solar(cls, observation_type: str) -> "DimensionKey":
        return cls("solar", observation_type, "")


@dataclass(frozen=True)
class RollupValue:
    """One rollup bucket's value for one metric, already in model space.

    ``value`` is ``None`` when the bucket exists but the metric is unusable
    (for example, too few SNR samples).
    """

    bucket_start: datetime
    value: float | None


@dataclass(frozen=True)
class BaselineSnapshot:
    dimension: DimensionKey
    metric: str
    resolution: Resolution
    # UTC hour (0-23) for hourly baselines, ISO weekday (1=Mon..7=Sun) for daily.
    slot: int
    as_of: datetime
    method: BaselineMethod
    quality: BaselineQuality
    sample_count: int
    transform: str
    center: float | None
    # Robust scale actually used for scoring: max(MAD, floor). None when insufficient.
    scale: float | None
    # Raw (unfloored) MAD, kept so "degenerate" is auditable.
    mad: float | None
    expected_value: float | None
    cohort_start: datetime | None
    cohort_end: datetime | None
    baseline_version: str

    @property
    def is_usable(self) -> bool:
        return self.quality in (BaselineQuality.SUFFICIENT, BaselineQuality.DEGENERATE)


class Direction(StrEnum):
    HIGH = "high"
    LOW = "low"


class AnomalyType(StrEnum):
    PROPAGATION = "propagation"
    STATION = "station"
    SOLAR = "solar"


class Severity(StrEnum):
    INFO = "info"
    MINOR = "minor"
    MAJOR = "major"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return list(Severity).index(self)


@dataclass(frozen=True)
class SignalEvidence:
    """One metric's departure from its baseline (Anomaly_Detection.md 6.4)."""

    metric: str
    actual_value: float
    expected_value: float
    robust_z: float
    # min(|z|, cap) / cap: bounded so one metric cannot dominate the score.
    magnitude: float
    direction: Direction
    weight: float
    baseline_quality: str
    baseline_method: str
    center: float
    scale: float
    sample_count: int

    def to_json(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "actual_value": self.actual_value,
            "expected_value": self.expected_value,
            "robust_z": round(self.robust_z, 4),
            "magnitude": round(self.magnitude, 4),
            "direction": self.direction.value,
            "weight": self.weight,
            "baseline_quality": self.baseline_quality,
            "baseline_method": self.baseline_method,
            "center": self.center,
            "scale": self.scale,
            "sample_count": self.sample_count,
        }


@dataclass(frozen=True)
class SolarContext:
    """Geomagnetic conditions aligned with a bucket: correlation, never cause."""

    kp_max: float
    storm_level: str | None  # "G1".."G5" when Kp >= 5

    def to_json(self) -> dict[str, Any]:
        return {"kp_max": self.kp_max, "storm_level": self.storm_level}


@dataclass(frozen=True)
class AnomalyCandidate:
    dimension: DimensionKey
    resolution: Resolution
    bucket_start: datetime
    bucket_end: datetime
    anomaly_type: AnomalyType
    severity: Severity
    score: float
    primary_metric: str
    direction: Direction
    robust_z: float | None
    detector_version: str
    baseline_version: str
    # "mixed" when a radio departure coincides with a geomagnetic storm.
    subtype: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
