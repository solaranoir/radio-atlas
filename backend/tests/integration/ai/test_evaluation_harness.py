"""The evaluation harness against Postgres (Story 7.2): runs, storage, escalation, CLI."""

import json
from pathlib import Path

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.ai.evaluation import harness_cli
from app.ai.evaluation.harness import (
    EvaluationStore,
    Recorded,
    render_run,
    run_forecasts,
    run_recorded,
    run_stories,
)
from app.ai.stories.models import QSOStory
from app.ai.stories.repository import _story_json
from app.forecast.backtest import Reliability
from app.infrastructure.database.models import (
    EvaluationResultRecord,
    EvidenceBundleRecord,
    QSOStoryRecord,
    ReviewItemRecord,
)
from tests.integration.ai.test_story_repository import old, stored_story
from tests.unit.ai.evaluation.test_harness import OK_CONTEXT, model_score
from tests.unit.ai.stories.test_story_contract import evidence, output, sections

pytestmark = pytest.mark.integration

MADE_UP = sections(
    ("observation", "20m FT8 had about 40,000 reports.", [1]),
    ("explanation", "Kp reached 7 at 14:40 UTC.", [2]),
    OK_CONTEXT,
)


@pytest.fixture
def session(db_session: Session) -> Session:
    # Inside the test's rolled-back transaction: start from empty tables.
    for table in (EvaluationResultRecord, ReviewItemRecord, QSOStoryRecord):
        db_session.execute(delete(table))
    return db_session


def add(session: Session, story: QSOStory, *, withdrawn: bool = False) -> QSOStory:
    session.merge(
        EvidenceBundleRecord(
            fingerprint=story.provenance.bundle_fingerprint,
            bundle=story.evidence.model_dump(mode="json"),
        )
    )
    session.add(
        QSOStoryRecord(
            id=story.id,
            subject_key="a" * 64,
            template=story.provenance.template,
            model=story.provenance.model,
            bundle_fingerprint=story.provenance.bundle_fingerprint,
            settled=True,
            story=_story_json(story),
            created_at=story.provenance.generated_at,
            withdrawn_at=old() if withdrawn else None,
        )
    )
    session.flush()
    return story


def queued(session: Session) -> list[tuple[str, str]]:
    rows = session.execute(select(ReviewItemRecord.output_ref, ReviewItemRecord.reasons))
    return sorted((ref, reasons[0]) for ref, reasons in rows)


def test_a_run_scores_stores_and_queues_failing_stories(session: Session) -> None:
    good = add(session, stored_story(old()))
    bad = add(session, stored_story(old(), sections=MADE_UP))
    add(session, stored_story(old(), sections=MADE_UP), withdrawn=True)

    run = run_stories(session)

    assert run.verdicts == {"pass": 1, "fail": 1}
    assert run.escalated == 1
    assert queued(session) == [(str(bad.id), "critical_failure")]
    stored = EvaluationStore(session).results("qso_story", run_id=run.id)
    assert {(r.ref, r.evaluation.verdict) for r in stored} == {
        (str(good.id), "pass"),
        (str(bad.id), "fail"),
    }
    failing = next(r for r in stored if r.ref == str(bad.id))
    assert (
        failing.evaluation.scores
        == next(r for r in run.results if r.ref == str(bad.id)).evaluation.scores
    )


def test_stories_already_evaluated_are_skipped_unless_asked(session: Session) -> None:
    add(session, stored_story(old()))
    run_stories(session)

    assert run_stories(session).results == ()
    assert len(run_stories(session, again=True).results) == 1


def test_a_run_can_be_limited_to_templates(session: Session) -> None:
    add(session, stored_story(old()))

    assert run_stories(session, templates=["qso_story@9"]).results == ()


def test_recorded_outputs_are_stored_but_never_queued(session: Session) -> None:
    bundle = evidence()
    replies = [
        Recorded(
            ref="r1",
            template="qso_story@1",
            model="mock",
            bundle=bundle,
            output=json.dumps(output()),
        ),
        Recorded(ref="r2", template="qso_story@1", model="mock", bundle=bundle, output="not json"),
    ]

    run = run_recorded(session, replies)

    assert run.verdicts == {"pass": 1, "fail": 1}
    assert run.escalated == 0
    assert queued(session) == []


def test_forecast_models_are_evaluated_and_a_failing_one_queued(session: Session) -> None:
    scores = [
        model_score(),
        model_score(model="persistence", skill=None),
        model_score(model="worse", skill=-0.1),
    ]

    run = run_forecasts(session, scores, {"seasonal_baseline": "seasonal-v2", "persistence": "p1"})

    assert {(r.ref, r.evaluation.verdict) for r in run.results} == {
        ("seasonal_baseline@seasonal-v2", "pass"),
        ("persistence@p1", "incomplete"),
        ("worse@unknown", "fail"),
    }
    assert queued(session) == [("worse@unknown", "critical_failure")]
    stored = EvaluationStore(session).results("forecast")
    assert next(r for r in stored if r.subject == "worse").metrics["skill"] == -0.1


def test_the_reference_model_is_reported_but_never_queued(session: Session) -> None:
    # Persistence is the yardstick: no skill of its own, and here badly calibrated.
    persistence = model_score(
        model="persistence",
        skill=None,
        reliability=(Reliability(0.9, 1.0, 100, 1.0, 0.7),),
    )

    run = run_forecasts(session, [persistence], {"persistence": "persistence-v2"})

    (result,) = run.results
    # Calibration scored 0, which alone would queue any other model.
    assert result.evaluation.verdict == "review"
    assert result.metrics["reference"] is True
    assert run.escalated == 0
    assert queued(session) == []
    assert "(reference model: reported, never queued)" in render_run(run)


def write_replies(path: Path, template: str, text: str) -> None:
    line = Recorded(
        ref=f"{template}-1", template=template, model="mock", bundle=evidence(), output=text
    )
    with path.open("a") as file:
        file.write(line.model_dump_json() + "\n")


def test_the_cli_compares_versions_and_exits_1_on_a_regression(
    session: Session, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    replies = tmp_path / "replies.jsonl"
    write_replies(replies, "qso_story@1", json.dumps(output()))
    write_replies(replies, "qso_story@2", json.dumps(output(sections=MADE_UP)))
    assert harness_cli.main(["recorded", str(replies)], session=session) == 0
    capsys.readouterr()

    assert harness_cli.main(["compare", "qso_story@1", "qso_story@2"], session=session) == 1
    report = capsys.readouterr().out
    assert "**Regression**" in report
    assert "passed under qso_story@1 and fail under qso_story@2" in report

    assert harness_cli.main(["compare", "qso_story@2", "qso_story@1"], session=session) == 0


def test_the_cli_reports_a_missing_version(
    session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    assert harness_cli.main(["compare", "qso_story@1", "qso_story@2"], session=session) == 2
    assert "No results for qso_story@1" in capsys.readouterr().err


def test_the_cli_runs_stories(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    add(session, stored_story(old(), sections=MADE_UP))

    assert harness_cli.main(["stories", "--no-escalate"], session=session) == 0

    report = capsys.readouterr().out
    assert "1 output(s), 1 fail; 0 queued for review" in report
    assert "story.facts_grounded: observation: 40000 not in the evidence it cites" in report
    assert queued(session) == []
