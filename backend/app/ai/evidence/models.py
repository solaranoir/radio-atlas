"""Evidence the AI layer may cite (Phase 4 Story 1.1, ADR-004).

An ``Evidence`` item is one fact stated by our own code from measured or
modeled data, never by a model. Each item carries:

- a stable ``id`` that generated text cites, derived from what the fact is
  about (its kind, source, window and observation filter), not its values,
  so the same fact keeps its id when late data changes a count;
- ``source``: the record the fact was read from (raw observations, a rollup,
  a statistic or an anomaly);
- ``observations``: the exact raw-observation filter behind it, in the shape
  the anomaly API already uses (``source_observations``), so every item can
  be traced back to source observations even when it was read from a rollup;
- ``confidence``: how complete and reliable the underlying data is.

An ``EvidenceBundle`` is the set of items assembled for one subject: an
anomaly, a time window, or a path between two stations. Its ``fingerprint``
changes only when the facts change, which makes it the cache key for
generated stories (Story 4.2, ADR-011).

Raw spots are deleted after the retention window while rollups and anomalies
are kept, so ``observations.retained`` can become false over time. It is left
out of ids and fingerprints: an aged-out link does not change the fact.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Bumped when the meaning of any field changes; stored with every bundle.
EVIDENCE_SCHEMA_VERSION = "1"
# Upper bound on items per bundle. Every item is sent to the model, so this
# bounds prompt size and cost (ADR-011); Story 1.3 selects the top items.
MAX_BUNDLE_ITEMS = 40

EVIDENCE_ID_PATTERN = re.compile(r"^ev_[0-9a-f]{16}$")
_METRIC_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(UTC)


def _digest(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ObservationFilter(_Frozen):
    """Which raw rows a fact was computed from, within its time window.

    Spots: any of ``band``, ``mode``, ``sender``, ``receiver``, or a
    ``callsign`` with its ``direction`` (as the station rollups use). Solar
    readings: ``observation_type`` only.
    """

    band: str | None = None
    mode: str | None = None
    callsign: str | None = None
    direction: Literal["sender", "receiver"] | None = None
    sender: str | None = None
    receiver: str | None = None
    observation_type: str | None = None

    @model_validator(mode="after")
    def _callsign_needs_direction(self) -> ObservationFilter:
        if (self.callsign is None) != (self.direction is None):
            raise ValueError("callsign and direction go together")
        return self

    def spot_fields(self) -> set[str]:
        return {
            name
            for name in ("band", "mode", "callsign", "sender", "receiver")
            if getattr(self, name) is not None
        }


class ObservationLink(_Frozen):
    """The raw observations behind a fact: same shape as ``source_observations``.

    ``end_time`` is exclusive. ``retained`` is false once the rows have aged
    out of raw storage; the fact itself stays valid.
    """

    kind: Literal["spots", "solar_conditions"]
    start_time: datetime
    end_time: datetime
    filters: ObservationFilter = Field(default_factory=ObservationFilter)
    retained: bool

    _utc_times = field_validator("start_time", "end_time")(_utc)

    @model_validator(mode="after")
    def _check(self) -> ObservationLink:
        if self.start_time >= self.end_time:
            raise ValueError("start_time must be before end_time")
        if self.kind == "solar_conditions":
            if self.filters.observation_type is None or self.filters.spot_fields():
                raise ValueError("solar_conditions links filter on observation_type only")
        elif self.filters.observation_type is not None:
            raise ValueError("spot links cannot filter on observation_type")
        return self

    def identity(self) -> dict[str, Any]:
        """The link without ``retained``, which changes as data ages out."""

        return self.model_dump(mode="json", exclude={"retained"}, exclude_none=True)


class ObservationsSource(_Frozen):
    """Computed directly from raw spots or solar readings."""

    type: Literal["observations"] = "observations"


class RollupSource(_Frozen):
    """Read from hourly or daily rollup buckets (exact aggregates of spots).

    ``bucket_start`` is the first bucket and ``bucket_end`` the end of the
    last (exclusive): one bucket or several summed together.
    """

    type: Literal["rollup"] = "rollup"
    table: Literal[
        "analytics_band_hourly",
        "analytics_band_daily",
        "analytics_station_hourly",
        "analytics_station_daily",
    ]
    bucket_start: datetime
    bucket_end: datetime

    _utc_buckets = field_validator("bucket_start", "bucket_end")(_utc)

    @model_validator(mode="after")
    def _check(self) -> RollupSource:
        if self.bucket_start >= self.bucket_end:
            raise ValueError("bucket_start must be before bucket_end")
        return self


class StatisticSource(_Frozen):
    """Read from the statistics engine (Phase 3 Epic 2)."""

    type: Literal["statistic"] = "statistic"
    statistic: Literal["bands", "stations", "solar_correlation"]
    params: dict[str, str] = Field(default_factory=dict)


class AnomalySource(_Frozen):
    """A stored anomaly event (Phase 3 Epic 5)."""

    type: Literal["anomaly"] = "anomaly"
    anomaly_id: uuid.UUID
    detector_version: str


EvidenceSource = Annotated[
    ObservationsSource | RollupSource | StatisticSource | AnomalySource,
    Field(discriminator="type"),
]

# ADR-004's information hierarchy. Aggregates of measurements count as
# observed; scores, baselines and correlations are modeled.
EvidenceTier = Literal["observed", "modeled"]
_TIER_BY_SOURCE: dict[str, EvidenceTier] = {
    "observations": "observed",
    "rollup": "observed",
    "statistic": "modeled",
    "anomaly": "modeled",
}


class EvidenceMetric(_Frozen):
    """One value of a fact, with its unit and, for comparisons, the expected value."""

    name: str
    value: float | int | str | bool | None
    unit: str | None = None
    expected: float | None = None

    @field_validator("name")
    @classmethod
    def _snake_case(cls, value: str) -> str:
        if not _METRIC_NAME.fullmatch(value):
            raise ValueError("metric names are snake_case")
        return value


class EvidenceConfidence(_Frozen):
    """How complete and reliable the data behind a fact is.

    ``level`` is what the UI shows (ADR-004: high, medium or low). The other
    fields say why: how many observations the fact rests on, what share of
    its window had data, the anomaly baseline's quality where one applies,
    and short reasons for any downgrade. Story 1.3 sets levels from these.
    """

    level: Literal["high", "medium", "low"]
    sample_count: int | None = Field(default=None, ge=0)
    coverage: float | None = Field(default=None, ge=0.0, le=1.0)
    baseline_quality: Literal["sufficient", "sparse", "degenerate"] | None = None
    reasons: tuple[str, ...] = ()


EvidenceKind = Literal[
    "band_activity",
    "station_activity",
    "path_activity",
    "solar_condition",
    "statistic",
    "anomaly",
]


class Evidence(_Frozen):
    """One citable fact. ``id`` is derived and checked; leave it empty to derive it."""

    id: str = ""
    kind: EvidenceKind
    # A plain-language statement of the fact, written by code from ``metrics``.
    statement: str = Field(min_length=1, max_length=500)
    window_start: datetime
    window_end: datetime
    metrics: tuple[EvidenceMetric, ...] = Field(min_length=1)
    source: EvidenceSource
    observations: ObservationLink
    confidence: EvidenceConfidence

    _utc_window = field_validator("window_start", "window_end")(_utc)

    @property
    def tier(self) -> EvidenceTier:
        """Observed (measured) or modeled (calculated), per ADR-004."""

        return _TIER_BY_SOURCE[self.source.type]

    def identity(self) -> dict[str, Any]:
        """What the fact is about; its id is a digest of this."""

        return {
            "kind": self.kind,
            "window": [self.window_start.isoformat(), self.window_end.isoformat()],
            "source": self.source.model_dump(mode="json"),
            "observations": self.observations.identity(),
        }

    @model_validator(mode="after")
    def _check(self) -> Evidence:
        if self.window_start >= self.window_end:
            raise ValueError("window_start must be before window_end")
        link = self.observations
        if link.start_time > self.window_start or link.end_time < self.window_end:
            raise ValueError("the observation link must cover the evidence window")
        if len({metric.name for metric in self.metrics}) != len(self.metrics):
            raise ValueError("metric names must be unique")
        derived = "ev_" + _digest(self.identity())[:16]
        if not self.id:
            # Frozen model: set the derived id once, during validation.
            object.__setattr__(self, "id", derived)
        elif self.id != derived:
            raise ValueError(f"id {self.id} does not match its content ({derived})")
        return self


class EvidenceSubject(_Frozen):
    """What a bundle explains: an anomaly, a time window, or a path."""

    type: Literal["anomaly", "window", "path"]
    start_time: datetime
    end_time: datetime
    anomaly_id: uuid.UUID | None = None
    band: str | None = None
    mode: str | None = None
    callsign: str | None = None
    sender: str | None = None
    receiver: str | None = None

    _utc_times = field_validator("start_time", "end_time")(_utc)

    @model_validator(mode="after")
    def _check(self) -> EvidenceSubject:
        if self.start_time >= self.end_time:
            raise ValueError("start_time must be before end_time")
        if (self.type == "anomaly") != (self.anomaly_id is not None):
            raise ValueError("anomaly_id is required for, and only for, anomaly subjects")
        if self.type == "path" and (self.sender is None or self.receiver is None):
            raise ValueError("path subjects need a sender and a receiver")
        return self


class EvidenceGap(_Frozen):
    """Evidence the builder looked for and could not find, so stories can say so."""

    kind: EvidenceKind
    reason: str = Field(min_length=1, max_length=300)


class EvidenceBundle(_Frozen):
    """The evidence for one subject, in ranked order (most relevant first)."""

    schema_version: str = EVIDENCE_SCHEMA_VERSION
    subject: EvidenceSubject
    items: tuple[Evidence, ...] = Field(max_length=MAX_BUNDLE_ITEMS)
    gaps: tuple[EvidenceGap, ...] = ()
    # Version of the code that built the bundle, for regression comparisons.
    builder_version: str = Field(min_length=1)
    built_at: datetime

    _utc_built = field_validator("built_at")(_utc)

    @model_validator(mode="after")
    def _unique_ids(self) -> EvidenceBundle:
        ids = [item.id for item in self.items]
        if len(set(ids)) != len(ids):
            raise ValueError("evidence ids must be unique within a bundle")
        return self

    def get(self, evidence_id: str) -> Evidence:
        """The item a citation refers to; ``KeyError`` if the bundle has none."""

        for item in self.items:
            if item.id == evidence_id:
                return item
        raise KeyError(evidence_id)

    def fingerprint(self) -> str:
        """Changes only when the facts change: the cache key for generated stories.

        Covers the subject, each item's id, statement, metrics and confidence,
        the gaps and the versions. Leaves out ``built_at`` and ``retained``.
        """

        return _digest(
            {
                "schema_version": self.schema_version,
                "builder_version": self.builder_version,
                "subject": self.subject.model_dump(mode="json", exclude_none=True),
                "items": [
                    item.model_dump(
                        mode="json",
                        include={"id", "statement", "metrics", "confidence"},
                    )
                    for item in self.items
                ],
                "gaps": [gap.model_dump(mode="json") for gap in self.gaps],
            }
        )
