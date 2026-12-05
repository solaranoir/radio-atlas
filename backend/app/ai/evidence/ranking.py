"""Score, de-duplicate, rank and select evidence (Phase 4 Story 1.3).

``build_bundle(retrieval, built_at=...)`` turns what retrieval found into an
``EvidenceBundle``: the most relevant, most reliable items first, at most
``MAX_BUNDLE_ITEMS`` of them. Every number here is deterministic, so the same
retrieval always gives the same bundle and the same fingerprint.

Each item gets two scores in [0, 1]:

- **relevance**: how much the fact bears on the subject. The product of a
  weight for its kind (which depends on the subject type), how well its scope
  matches the subject's band, mode and callsigns, how much of the subject's
  time it covers, and how notable it is (anomaly score, distance from the
  expected value, activity volume, capped at half, or Kp).
- **reliability**: how far it can be trusted. The product of a weight for its
  source (exact aggregates above modeled results, ADR-004) and its
  confidence level.

Items are ranked by relevance times reliability. The subject's own anomaly
always comes first. An item whose metrics another higher-ranked item on the
same observations already states is dropped as a duplicate. Selection keeps
any one kind to half the bundle while other kinds are waiting, so a busy hour
with dozens of band and mode pairs still leaves room for stations, the Sun
and anomalies.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.ai.evidence.models import (
    MAX_BUNDLE_ITEMS,
    Evidence,
    EvidenceBundle,
    EvidenceKind,
    EvidenceSubject,
)
from app.ai.evidence.retrieval import BUILDER_VERSION, Retrieval

RANKING_VERSION = "ranking-2"

# How much each kind of fact matters for each kind of subject.
KIND_WEIGHTS: dict[str, dict[EvidenceKind, float]] = {
    "anomaly": {
        "anomaly": 1.0,
        "statistic": 0.9,
        "band_activity": 0.85,
        "station_activity": 0.7,
        "path_activity": 0.7,
        "solar_condition": 0.7,
    },
    "window": {
        # In a window, an anomaly is the headline.
        "anomaly": 1.0,
        "band_activity": 0.9,
        "statistic": 0.8,
        "station_activity": 0.8,
        "path_activity": 0.8,
        "solar_condition": 0.7,
    },
    "path": {
        "path_activity": 1.0,
        "station_activity": 0.85,
        "anomaly": 0.8,
        "band_activity": 0.7,
        "statistic": 0.7,
        "solar_condition": 0.6,
    },
}
# Source reliability (ADR-004): exact aggregates of measurements first, then
# results that involve a baseline or a model.
SOURCE_WEIGHTS = {"observations": 1.0, "rollup": 1.0, "statistic": 0.9, "anomaly": 0.85}
CONFIDENCE_WEIGHTS = {"high": 1.0, "medium": 0.7, "low": 0.4}
# Scope: each subject dimension (band, mode, callsigns) an item is broader
# than multiplies relevance by this; a different band or station by MISMATCH.
BROADER = 0.75
MISMATCH = 0.3
# Solar conditions affect every path at once, so they are never broader than
# the subject; their notability (Kp, storm score) decides how they rank.
SOLAR_SCOPE = 1.0
# Minimum share of the subject's time an item counts as covering.
MIN_TEMPORAL = 0.1
# Notability adds up to this share of relevance on top of the base.
SALIENCE_SHARE = 0.4
# Most notability report volume alone can give.
VOLUME_SALIENCE = 0.5
# One kind may fill at most this share of the bundle while others wait.
MAX_KIND_SHARE = 0.5


@dataclass(frozen=True)
class ScoredEvidence:
    item: Evidence
    relevance: float
    reliability: float
    pinned: bool = False

    @property
    def score(self) -> float:
        return self.relevance * self.reliability


def _span(start: datetime, end: datetime) -> timedelta:
    return end - start


def temporal_overlap(item: Evidence, subject: EvidenceSubject) -> float:
    """Share of the shorter of the two windows that the other covers."""

    overlap = min(item.window_end, subject.end_time) - max(item.window_start, subject.start_time)
    shorter = min(
        _span(item.window_start, item.window_end), _span(subject.start_time, subject.end_time)
    )
    return max(overlap / shorter, 0.0) if overlap > timedelta(0) else 0.0


def scope_match(item: Evidence, subject: EvidenceSubject) -> float:
    """1 when the item is about exactly the subject's band, mode and stations."""

    if item.observations.kind == "solar_conditions":
        return SOLAR_SCOPE
    filters = item.observations.filters
    item_calls = {call for call in (filters.callsign, filters.sender, filters.receiver) if call}
    subject_calls = {call for call in (subject.callsign, subject.sender, subject.receiver) if call}
    broader = 0
    for wanted, actual in ((subject.band, filters.band), (subject.mode, filters.mode)):
        if wanted is None:
            continue
        if actual is None:
            broader += 1
        elif actual != wanted:
            return MISMATCH
    if subject_calls:
        if not item_calls:
            broader += 1
        elif not item_calls & subject_calls:
            return MISMATCH
    return float(BROADER**broader)


def _numeric(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def salience(item: Evidence) -> float:
    """How notable the fact is, 0 to 1; 0.5 when nothing says either way."""

    signals: list[float] = []
    for metric in item.metrics:
        value = _numeric(metric.value)
        if value is None:
            continue
        if metric.name == "score" and item.kind == "anomaly":
            signals.append(min(max(value, 0.0), 1.0))
        elif metric.expected is not None:
            # A fourfold change either way counts as fully notable.
            ratio = (abs(value) + 1) / (abs(metric.expected) + 1)
            signals.append(min(abs(math.log(ratio)) / math.log(4), 1.0))
        elif metric.name == "observation_count":
            # Being busy is ordinary: volume alone makes a fact at most half as
            # notable as a real deviation (reached at 100,000 reports).
            signals.append(VOLUME_SALIENCE * min(math.log10(value + 1) / 5, 1.0))
        elif metric.name in ("kp_max", "kp_latest"):
            signals.append(min(value / 9, 1.0))
    return max(signals) if signals else 0.5


def relevance(item: Evidence, subject: EvidenceSubject) -> float:
    weight = KIND_WEIGHTS[subject.type][item.kind]
    temporal = max(temporal_overlap(item, subject), MIN_TEMPORAL)
    notable = (1 - SALIENCE_SHARE) + SALIENCE_SHARE * salience(item)
    return weight * scope_match(item, subject) * temporal * notable


def reliability(item: Evidence) -> float:
    return SOURCE_WEIGHTS[item.source.type] * CONFIDENCE_WEIGHTS[item.confidence.level]


def _is_subject(item: Evidence, subject: EvidenceSubject) -> bool:
    return (
        subject.anomaly_id is not None
        and item.source.type == "anomaly"
        and item.source.anomaly_id == subject.anomaly_id
    )


def score(items: Iterable[Evidence], subject: EvidenceSubject) -> list[ScoredEvidence]:
    """Scores, best first: the subject's anomaly, then by score, then by id."""

    scored = [
        ScoredEvidence(
            item=item,
            relevance=1.0 if _is_subject(item, subject) else relevance(item, subject),
            reliability=reliability(item),
            pinned=_is_subject(item, subject),
        )
        for item in items
    ]
    return sorted(scored, key=lambda entry: (not entry.pinned, -entry.score, entry.item.id))


def _states(item: Evidence) -> set[tuple[str, object]]:
    return {(metric.name, metric.value) for metric in item.metrics}


def deduplicate(ranked: Sequence[ScoredEvidence]) -> list[ScoredEvidence]:
    """Drops repeats, keeping the higher-ranked copy.

    A repeat has the same id as a kept item, or rests on the same
    observations (kind, window and filters) and states only metrics that a
    kept item on those observations already states with the same values.
    """

    kept: list[ScoredEvidence] = []
    ids: set[str] = set()
    by_link: dict[str, list[set[tuple[str, object]]]] = {}
    for entry in ranked:
        item = entry.item
        if item.id in ids:
            continue
        link = repr(sorted(item.observations.identity().items()))
        states = _states(item)
        if any(states <= other for other in by_link.get(link, [])):
            continue
        kept.append(entry)
        ids.add(item.id)
        by_link.setdefault(link, []).append(states)
    return kept


def select(ranked: Sequence[ScoredEvidence], limit: int = MAX_BUNDLE_ITEMS) -> list[Evidence]:
    """The top ``limit`` items in rank order, keeping any one kind to its share.

    Items held back by the kind share fill remaining places, in rank order,
    once nothing else is left.
    """

    per_kind = max(1, math.floor(limit * MAX_KIND_SHARE))
    chosen: list[ScoredEvidence] = []
    held: list[ScoredEvidence] = []
    counts: Counter[str] = Counter()
    for entry in ranked:
        if len(chosen) >= limit:
            break
        if not entry.pinned and counts[entry.item.kind] >= per_kind:
            held.append(entry)
            continue
        chosen.append(entry)
        counts[entry.item.kind] += 1
    chosen.extend(held[: limit - len(chosen)])
    order = {id(entry): index for index, entry in enumerate(ranked)}
    return [entry.item for entry in sorted(chosen, key=lambda entry: order[id(entry)])]


def rank(retrieval: Retrieval) -> list[ScoredEvidence]:
    """All retrieved items, scored, de-duplicated and in rank order."""

    return deduplicate(score(retrieval.items, retrieval.subject))


def build_bundle(
    retrieval: Retrieval, *, built_at: datetime, limit: int = MAX_BUNDLE_ITEMS
) -> EvidenceBundle:
    return EvidenceBundle(
        subject=retrieval.subject,
        items=tuple(select(rank(retrieval), limit)),
        gaps=tuple(retrieval.gaps),
        builder_version=f"{BUILDER_VERSION}+{RANKING_VERSION}",
        built_at=built_at,
    )
