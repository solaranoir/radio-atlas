import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.ai.evidence.models import Evidence, EvidenceGap, EvidenceSubject
from app.ai.evidence.ranking import (
    BROADER,
    MISMATCH,
    RANKING_VERSION,
    SOLAR_SCOPE,
    build_bundle,
    deduplicate,
    rank,
    relevance,
    reliability,
    salience,
    scope_match,
    score,
    select,
    temporal_overlap,
)
from app.ai.evidence.retrieval import BUILDER_VERSION, Retrieval

START = datetime(2031, 3, 10, 14, tzinfo=UTC)
END = START + timedelta(hours=1)
ANOMALY_ID = uuid.UUID("6f1c0a52-8d3e-5b7a-9c41-2e8f0d6b3a17")

SUBJECT = EvidenceSubject(
    type="anomaly",
    anomaly_id=ANOMALY_ID,
    start_time=START,
    end_time=END,
    band="20m",
    mode="FT8",
)


def evidence(
    kind: str = "band_activity",
    *,
    filters: dict[str, str] | None = None,
    metrics: list[dict[str, Any]] | None = None,
    level: str = "high",
    source: dict[str, Any] | None = None,
    start: datetime = START,
    end: datetime = END,
    link_kind: str = "spots",
) -> Evidence:
    if filters is None:
        filters = {"band": "20m", "mode": "FT8"}
    return Evidence.model_validate(
        {
            "kind": kind,
            "statement": f"{kind} {filters}",
            "window_start": start,
            "window_end": end,
            "metrics": metrics or [{"name": "observation_count", "value": 1000}],
            "source": source
            or {
                "type": "rollup",
                "table": "analytics_band_hourly",
                "bucket_start": start,
                "bucket_end": end,
            },
            "observations": {
                "kind": link_kind,
                "start_time": start,
                "end_time": end,
                "filters": filters,
                "retained": True,
            },
            "confidence": {"level": level},
        }
    )


def anomaly(anomaly_id: uuid.UUID, score_value: float, **kwargs: Any) -> Evidence:
    return evidence(
        "anomaly",
        source={"type": "anomaly", "anomaly_id": anomaly_id, "detector_version": "d1"},
        metrics=[{"name": "severity", "value": "major"}, {"name": "score", "value": score_value}],
        **kwargs,
    )


def kp(value: float) -> Evidence:
    return evidence(
        "solar_condition",
        link_kind="solar_conditions",
        filters={"observation_type": "kp_index"},
        source={"type": "observations"},
        metrics=[{"name": "kp_max", "value": value}],
        start=START - timedelta(hours=3),
    )


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        ({"band": "20m", "mode": "FT8"}, 1.0),
        ({"band": "20m"}, BROADER),
        ({}, BROADER**2),
        ({"band": "40m", "mode": "FT8"}, MISMATCH),
        ({"band": "20m", "mode": "FT4"}, MISMATCH),
        # The subject names no station, so a station fact is only broader on band and mode.
        ({"callsign": "K1ABC", "direction": "receiver"}, BROADER**2),
    ],
)
def test_scope_match(filters: dict[str, str], expected: float) -> None:
    assert scope_match(evidence(filters=filters), SUBJECT) == pytest.approx(expected)


def test_scope_match_for_stations_and_the_sun() -> None:
    path = EvidenceSubject(
        type="path", start_time=START, end_time=END, sender="DX1A", receiver="K1ABC"
    )
    station = {"callsign": "K1ABC", "direction": "sender"}

    assert scope_match(evidence(filters=station), path) == 1.0
    assert scope_match(evidence(filters={**station, "callsign": "W2XYZ"}), path) == MISMATCH
    assert scope_match(evidence(filters={"band": "20m"}), path) == BROADER
    assert scope_match(kp(5), path) == SOLAR_SCOPE


def test_temporal_overlap_uses_the_shorter_window() -> None:
    # A 24-hour baseline statistic that includes the subject's hour covers all of it.
    assert temporal_overlap(evidence(start=START - timedelta(hours=24)), SUBJECT) == 1.0
    half = evidence(start=START + timedelta(minutes=30), end=END + timedelta(minutes=30))
    assert temporal_overlap(half, SUBJECT) == pytest.approx(0.5)
    earlier = evidence(start=START - timedelta(hours=6), end=START - timedelta(hours=5))
    assert temporal_overlap(earlier, SUBJECT) == 0.0


@pytest.mark.parametrize(
    ("metrics", "expected"),
    [
        # Volume alone is at most half as notable as a deviation.
        ([{"name": "observation_count", "value": 99_999}], 0.5),
        ([{"name": "observation_count", "value": 9}], 0.1),
        # Four times the expected count is fully notable; matching it is not notable.
        ([{"name": "observation_count", "value": 399, "expected": 99.0}], 1.0),
        ([{"name": "opening_strength", "value": 100, "expected": 100.0}], 0.0),
        ([{"name": "kp_max", "value": 4.5}], 0.5),
        ([{"name": "bands", "value": "20m"}], 0.5),
    ],
)
def test_salience(metrics: list[dict[str, Any]], expected: float) -> None:
    assert salience(evidence(metrics=metrics)) == pytest.approx(expected)


def test_reliability_weights_source_and_confidence() -> None:
    rollup = evidence()
    modeled = anomaly(uuid.uuid4(), 0.5)
    uncertain = evidence(level="low")

    assert reliability(rollup) == 1.0
    assert reliability(modeled) == pytest.approx(0.85)
    assert reliability(uncertain) == pytest.approx(0.4)


def test_relevance_prefers_in_scope_notable_facts() -> None:
    busy = evidence(metrics=[{"name": "observation_count", "value": 50_000}])
    quiet = evidence(metrics=[{"name": "observation_count", "value": 5}])
    other_band = evidence(
        filters={"band": "40m", "mode": "FT8"},
        metrics=[{"name": "observation_count", "value": 50_000}],
    )

    assert relevance(busy, SUBJECT) > relevance(quiet, SUBJECT) > relevance(other_band, SUBJECT)


def test_the_subjects_anomaly_comes_first() -> None:
    own = anomaly(ANOMALY_ID, 0.2, level="low")
    other = anomaly(uuid.uuid4(), 0.3)
    band = evidence(metrics=[{"name": "observation_count", "value": 99_999}])

    ranked = score([band, other, own], SUBJECT)

    assert [entry.item for entry in ranked] == [own, band, other]
    assert ranked[0].pinned and ranked[0].relevance == 1.0


def test_ranking_is_deterministic() -> None:
    items = [evidence(filters={"band": band, "mode": "FT8"}) for band in ("10m", "15m", "40m")]

    forward = [entry.item.id for entry in score(items, SUBJECT)]
    backward = [entry.item.id for entry in score(reversed(items), SUBJECT)]

    assert forward == backward == sorted(forward)


def test_deduplicate_drops_repeated_facts() -> None:
    rollup = evidence(
        metrics=[{"name": "observation_count", "value": 5}, {"name": "x", "value": 1}]
    )
    # Same observations and a subset of the same values, read from raw spots.
    restated = evidence(
        metrics=[{"name": "observation_count", "value": 5}], source={"type": "observations"}
    )
    # Same observations but a value the rollup doesn't state: kept.
    different = evidence(
        metrics=[{"name": "observation_count", "value": 6}], source={"type": "observations"}
    )
    ranked = score([rollup, restated, different, rollup], SUBJECT)

    kept = [entry.item for entry in deduplicate(ranked)]

    assert rollup in kept and different in kept
    assert restated not in kept
    assert len(kept) == 2


def test_select_keeps_room_for_other_kinds() -> None:
    bands = [
        evidence(
            filters={"band": "20m", "mode": f"M{index}"},
            metrics=[{"name": "observation_count", "value": 90_000 - index}],
        )
        for index in range(10)
    ]
    others = [kp(3), anomaly(uuid.uuid4(), 0.1)]
    ranked = score(bands + others, SUBJECT)

    chosen = select(ranked, limit=6)

    # Three band facts fill their share, the two others get in, and the one
    # place left goes to the best held-back band fact.
    assert len(chosen) == 6
    assert sum(item.kind == "band_activity" for item in chosen) == 4
    assert set(others) <= set(chosen)
    # Rank order is preserved.
    positions = {entry.item.id: index for index, entry in enumerate(ranked)}
    assert [positions[item.id] for item in chosen] == sorted(positions[item.id] for item in chosen)


def test_select_fills_spare_places_with_held_items() -> None:
    bands = [evidence(filters={"band": "20m", "mode": f"M{index}"}) for index in range(5)]

    chosen = select(score(bands, SUBJECT), limit=4)

    assert len(chosen) == 4


def test_build_bundle() -> None:
    own = anomaly(ANOMALY_ID, 0.7)
    retrieval = Retrieval(
        subject=SUBJECT,
        items=[evidence(), kp(6), own, evidence()],
        gaps=[EvidenceGap(kind="station_activity", reason="No stations.")],
    )

    bundle = build_bundle(retrieval, built_at=END)
    again = build_bundle(retrieval, built_at=END + timedelta(days=1))

    assert bundle.items[0] == own
    assert len(bundle.items) == 3
    assert bundle.gaps == tuple(retrieval.gaps)
    assert bundle.builder_version == f"{BUILDER_VERSION}+{RANKING_VERSION}"
    assert again.fingerprint() == bundle.fingerprint()
    assert [entry.item for entry in rank(retrieval)] == list(bundle.items)
