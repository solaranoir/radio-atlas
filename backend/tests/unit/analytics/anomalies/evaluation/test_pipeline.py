"""Story 5.5 acceptance tests: the shipped detector end to end on known scenarios.

These run the production baseline and scoring code (the same functions the
worker uses) over synthetic hourly band rollups with labelled events. They
guard safety properties: no events on stable data, none during outages, strong
events found on the right band and direction, reproducible output. Sensitivity
to weaker events is a calibration question (issue #98) and is reported in
``docs/testing/Anomaly_Detection_Tests.md`` rather than asserted.
"""

from datetime import UTC, datetime, timedelta

import pytest

from app.analytics.anomalies.anomalies_cli import format_known_events
from app.analytics.anomalies.config import DEFAULT_SCORING_CONFIG
from app.analytics.anomalies.evaluation.models import KnownEvent
from app.analytics.anomalies.evaluation.pipeline import (
    PipelineRun,
    ScenarioEvent,
    run_detector,
    scenario_band_rows,
    summarize,
)
from app.analytics.anomalies.models import AnomalyCandidate, AnomalyType, Direction, Severity
from app.analytics.anomalies.scoring import score_solar

START = datetime(2026, 6, 1, tzinfo=UTC)
DAYS = 42
SCORE_FROM = START + timedelta(days=21)  # three weeks of history before scoring
END = START + timedelta(days=DAYS)
H = timedelta(hours=1)
D0 = START + timedelta(days=30)

OPENING = ScenarioEvent(D0 + 14 * H, D0 + 17 * H, 12.0, "10m opening x12", "10m")
BAND_DROP = ScenarioEvent(
    D0 + timedelta(days=2, hours=20), D0 + timedelta(days=2, hours=22), 0.05, "20m drop", "20m"
)
BLACKOUT = ScenarioEvent(
    D0 + timedelta(days=4, hours=12), D0 + timedelta(days=4, hours=14), 0.05, "all-band drop"
)
OUTAGE = tuple(D0 + timedelta(days=5, hours=h) for h in range(3, 9))


def _run(
    seed: int, events: tuple[ScenarioEvent, ...] = (), gaps: tuple[datetime, ...] = ()
) -> PipelineRun:
    rows = scenario_band_rows(days=DAYS, seed=seed, events=events, gaps=gaps)
    return run_detector(rows, start=SCORE_FROM, end=END)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_stable_data_produces_no_stored_events(seed: int) -> None:
    run = _run(seed)
    summary = summarize(run.candidates, [], scored_buckets=run.scored_buckets)

    assert summary.scored_days == 21
    assert len(run.scored_buckets) == 21 * 24
    # Diurnal and weekly swings plus Poisson noise, including two sparse bands.
    assert summary.false_positives_per_day <= 0.1


@pytest.fixture(scope="module")
def eventful() -> PipelineRun:
    return _run(3, events=(OPENING, BAND_DROP, BLACKOUT), gaps=OUTAGE)


def test_strong_single_band_events_are_found_on_the_right_band(eventful: PipelineRun) -> None:
    summary = summarize(
        eventful.candidates,
        [OPENING.known_event(), BAND_DROP.known_event()],
        scored_buckets=eventful.scored_buckets,
    )

    opening, drop = summary.matches
    assert opening.detected and drop.detected
    assert all(c.direction is Direction.HIGH for c in opening.candidates)
    assert {c.dimension.primary for c in opening.candidates} == {"10m"}
    assert all(c.direction is Direction.LOW for c in drop.candidates)
    assert all(c.anomaly_type is AnomalyType.PROPAGATION for c in opening.candidates)
    # Nothing else flagged across three scored weeks.
    assert summary.false_positives_per_day <= 0.1


def test_outage_hours_are_never_scored(eventful: PipelineRun) -> None:
    assert not set(OUTAGE) & set(eventful.scored_buckets)
    assert all(c.bucket_start not in OUTAGE for c in eventful.candidates)


def test_all_band_drop_is_treated_as_an_ingestion_problem(eventful: PipelineRun) -> None:
    """Documented gate (Anomaly_Detection.md section 11): when total activity falls
    below 25% of expected, drops are suppressed because they are indistinguishable
    from partial ingestion. Revisit with provider health checks (issue #102)."""

    inside = [c for c in eventful.candidates if BLACKOUT.start <= c.bucket_start < BLACKOUT.end]
    assert inside == []


def test_detector_is_deterministic(eventful: PipelineRun) -> None:
    again = _run(3, events=(OPENING, BAND_DROP, BLACKOUT), gaps=OUTAGE)

    assert again == eventful


def test_no_future_leakage() -> None:
    """Changing data after a bucket never changes that bucket's result."""

    base = scenario_band_rows(days=DAYS, seed=5)
    cut = START + timedelta(days=28)
    changed = [
        {**row, "observation_count": row["observation_count"] * 50}
        if row["bucket_start"] >= cut
        else row
        for row in base
    ]

    before = run_detector(base, start=SCORE_FROM, end=cut)
    after = run_detector(changed, start=SCORE_FROM, end=cut)
    assert before == after


def _band_candidate(eventful: PipelineRun) -> AnomalyCandidate:
    return next(c for c in eventful.candidates if c.dimension.primary == "10m")


def test_matching_rules(eventful: PipelineRun) -> None:
    opening = _band_candidate(eventful)
    storm = score_solar(
        resolution="hour",
        bucket_start=opening.bucket_start,
        bucket_end=opening.bucket_end,
        kp_max=8.0,
        config=DEFAULT_SCORING_CONFIG,
    )
    assert storm is not None
    other_band = KnownEvent(OPENING.start, OPENING.end, "20m only", band="20m")
    all_bands = KnownEvent(OPENING.start, OPENING.end, "all bands")
    later = KnownEvent(OPENING.end, OPENING.end + H, "after")

    summary = summarize([opening, storm], [other_band, all_bands, later], scored_buckets=[])

    assert [m.detected for m in summary.matches] == [False, True, False]
    # Solar candidates are excluded from both recall and false positives.
    assert summary.false_positives == ()
    assert summary.recall == pytest.approx(1 / 3)


def test_unmatched_candidates_count_as_false_positives(eventful: PipelineRun) -> None:
    opening = _band_candidate(eventful)

    summary = summarize([opening], [], scored_buckets=[opening.bucket_start])

    assert summary.false_positives == (opening,)
    assert summary.false_positives_per_day == 1.0
    assert summary.recall is None


def test_known_event_report(eventful: PipelineRun) -> None:
    summary = summarize(
        eventful.candidates,
        [OPENING.known_event(), BLACKOUT.known_event()],
        scored_buckets=eventful.scored_buckets,
    )

    report = format_known_events(summary)

    assert "Known events: 2; recall 50%" in report
    assert "| 10m opening x12 |" in report and "| 10m | yes | " in report
    assert "| all-band drop |" in report and "| all | no | - |" in report
    assert any(s.value in report for s in Severity)
