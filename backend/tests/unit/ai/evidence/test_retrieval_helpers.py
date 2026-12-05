from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from app.ai.evidence.models import EvidenceSubject
from app.ai.evidence.retrieval import (
    EvidenceRetriever,
    _amount,
    _count,
    _metric_name,
    _Scope,
    _span,
    assess_confidence,
)

HOUR = timedelta(hours=1)
START = datetime(2031, 3, 10, 14, tzinfo=UTC)


def subject(start: datetime, end: datetime, **fields: Any) -> EvidenceSubject:
    return EvidenceSubject(type="window", start_time=start, end_time=end, **fields)


@pytest.mark.parametrize(
    ("start", "end", "resolution", "scope_start", "scope_end", "buckets"),
    [
        (START, START + HOUR, "hour", START, START + HOUR, 1),
        # Partial hours widen to whole buckets.
        (
            START + timedelta(minutes=20),
            START + timedelta(minutes=40),
            "hour",
            START,
            START + HOUR,
            1,
        ),
        (START, START + 48 * HOUR, "hour", START, START + 48 * HOUR, 48),
        # Longer than 48 hours: whole days.
        (
            START,
            START + 49 * HOUR,
            "day",
            START.replace(hour=0),
            START.replace(hour=0) + timedelta(days=3),
            3,
        ),
    ],
)
def test_scope_widens_to_whole_buckets(
    start: datetime,
    end: datetime,
    resolution: str,
    scope_start: datetime,
    scope_end: datetime,
    buckets: int,
) -> None:
    scope = _Scope.of(subject(start, end))

    assert (scope.resolution, scope.start, scope.end) == (resolution, scope_start, scope_end)
    assert scope.bucket_count == buckets


@pytest.mark.parametrize(
    ("kwargs", "level", "reason"),
    [
        ({"sample_count": 5000, "coverage": 1.0}, "high", None),
        ({"sample_count": 150, "coverage": 1.0}, "medium", "150 observations"),
        ({"sample_count": 19, "coverage": 1.0}, "low", "only 19 observations"),
        ({"sample_count": 0, "coverage": 0.0}, "low", "only 0 observations"),
        ({"sample_count": 5000, "coverage": 0.75}, "medium", "data for 75% of the window"),
        ({"sample_count": 5000, "coverage": 0.25}, "low", "data for 25% of the window"),
        (
            {"sample_count": None, "coverage": None, "baseline_quality": "sparse"},
            "medium",
            "baseline built from little activity",
        ),
        (
            {"sample_count": None, "coverage": None, "baseline_quality": "degenerate"},
            "low",
            "baseline has almost no spread",
        ),
        ({"sample_count": None, "coverage": None}, "high", None),
        # Path thresholds: a single report is low, three are enough.
        ({"sample_count": 1, "coverage": None, "low_below": 2, "high_from": 3}, "low", None),
        ({"sample_count": 3, "coverage": None, "low_below": 2, "high_from": 3}, "high", None),
    ],
)
def test_assess_confidence(kwargs: dict[str, Any], level: str, reason: str | None) -> None:
    confidence = assess_confidence(**kwargs)

    assert confidence.level == level
    if reason is not None:
        assert reason in confidence.reasons
    if level == "high":
        assert confidence.reasons == ()


def test_the_lowest_factor_sets_the_level() -> None:
    confidence = assess_confidence(sample_count=150, coverage=0.3, baseline_quality="sparse")

    assert confidence.level == "low"
    assert len(confidence.reasons) == 3


@pytest.mark.parametrize(
    ("start", "end", "text"),
    [
        (START, START + HOUR, "14:00-15:00 UTC on 2031-03-10"),
        (START.replace(hour=23), START.replace(hour=23) + HOUR, "23:00-00:00 UTC on 2031-03-10"),
        (START, START + 25 * HOUR, "2031-03-10 14:00 to 2031-03-11 15:00 UTC"),
        (
            START.replace(hour=0),
            START.replace(hour=0) + timedelta(days=3),
            "2031-03-10 to 2031-03-12 UTC",
        ),
    ],
)
def test_span(start: datetime, end: datetime, text: str) -> None:
    assert _span(start, end) == text


@pytest.mark.parametrize(
    ("value", "text"), [(28900.0, "28,900"), (10.0, "10"), (0.0416667, "0.042"), (2.5, "2.5")]
)
def test_amount(value: float, text: str) -> None:
    assert _amount(value) == text


@pytest.mark.parametrize(
    ("metric", "name"),
    [
        ("observation_count", "observation_count"),
        ("SNR avg (dB)", "snr_avg__db"),
        ("95th_percentile", "metric_95th_percentile"),
        ("", "metric_"),
    ],
)
def test_metric_name(metric: str, name: str) -> None:
    assert _metric_name(metric) == name


def _event(dimension_type: str, dimension_key: str) -> Any:
    return SimpleNamespace(dimension_type=dimension_type, dimension_key=dimension_key)


@pytest.mark.parametrize(
    ("fields", "event", "related"),
    [
        ({}, _event("band", "band=40m|mode=CW"), True),
        ({"band": "20m"}, _event("band", "band=20m|mode=CW"), True),
        ({"band": "20m", "mode": "FT8"}, _event("band", "band=20m|mode=CW"), False),
        ({"band": "20m"}, _event("band", "band=40m|mode=FT8"), False),
        ({"band": "20m"}, _event("solar", "observation_type=kp_index"), True),
        ({"callsign": "K1ABC"}, _event("station", "callsign=K1ABC|direction=sender"), True),
        ({"callsign": "K1ABC"}, _event("station", "callsign=W2XYZ|direction=sender"), False),
        ({}, _event("station", "callsign=W2XYZ|direction=sender"), True),
    ],
)
def test_related_anomalies_match_the_subject(
    fields: dict[str, str], event: Any, related: bool
) -> None:
    assert EvidenceRetriever._concerns(subject(START, START + HOUR, **fields), event) is related


@pytest.mark.parametrize(
    ("number", "text"), [(0, "0 reports"), (1, "1 report"), (41230, "41,230 reports")]
)
def test_count(number: int, text: str) -> None:
    assert _count(number, "report") == text
