"""The human review workflow on Postgres (Phase 4 Story 7.3).

Everything runs in the test's transaction and is rolled back.
"""

import uuid
from collections.abc import Iterator
from contextlib import nullcontext
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.ai.evaluation import review_cli
from app.ai.evaluation.review import ReviewError, ReviewQueue
from app.ai.evaluation.rubric import RUBRIC, CriterionScore, evaluate
from app.ai.stories.repository import DatabaseStoryRepository, _story_json
from app.api.dependencies import get_db
from app.config import Settings, get_settings
from app.infrastructure.database.models import (
    EvidenceBundleRecord,
    QSOStoryRecord,
    ReviewItemRecord,
)
from app.main import create_app
from tests.integration.ai.test_story_repository import old, stored_story

pytestmark = pytest.mark.integration


@pytest.fixture
def queue(db_session: Session) -> ReviewQueue:
    db_session.execute(delete(ReviewItemRecord))
    return ReviewQueue(db_session)


def add_story(session: Session) -> uuid.UUID:
    story = stored_story(old())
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
            created_at=old(),
        )
    )
    session.flush()
    return story.id


def automatic(output: str, **overrides: int) -> list[CriterionScore]:
    return [
        CriterionScore(criterion=c.id, score=overrides.get(c.id, c.top), scorer="code")
        for c in RUBRIC.for_output(output)  # type: ignore[arg-type]
        if c.method == "automatic"
    ]


def test_low_automatic_scores_are_escalated_by_severity(queue: ReviewQueue) -> None:
    critical = evaluate("qso_story", automatic("qso_story", **{"story.facts_grounded": 0}))
    weak = evaluate(
        "forecast", automatic("forecast", **{"forecast.range_coverage": 0}), required=["automatic"]
    )
    fine = evaluate("forecast", automatic("forecast"), required=["automatic"])

    first = queue.escalate("story-1", critical)
    second = queue.escalate("seasonal-baseline-v3.abc", weak)

    assert queue.escalate("seasonal-baseline-v3.def", fine) is None
    assert first is not None and second is not None
    assert (first.priority, first.reasons, first.verdict) == (0, ["critical_failure"], "fail")
    assert (second.priority, second.reasons, second.verdict) == (1, ["low_score"], "review")
    assert [item.output_ref for item in queue.open_items()] == [
        "story-1",
        "seasonal-baseline-v3.abc",
    ]
    detail = queue.detail(first.id)
    assert detail.annotations[0].reviewer == "code"
    assert "story.facts_grounded" in (detail.annotations[0].comment or "")
    assert len(detail.evaluation.scores) == 2


def test_visitor_flags_queue_a_story_once_per_visitor(
    queue: ReviewQueue, db_session: Session
) -> None:
    story = add_story(db_session)

    item = queue.flag(story, visitor="v1", category="unclear", comment="What is Kp?")
    again = queue.flag(story, visitor="v1", category="unclear")
    queue.flag(story, visitor="v2", category="wrong")

    assert again.id == item.id
    assert item.priority == 2 and item.reasons == ["visitor_flag"]
    [listed] = queue.open_items()
    assert listed.flags == 2
    assert [f.category for f in queue.detail(item.id).flags] == ["unclear", "wrong"]


def test_many_wrong_flags_or_one_offensive_flag_go_to_the_top(
    queue: ReviewQueue, db_session: Session
) -> None:
    wrong, offensive = add_story(db_session), add_story(db_session)

    for n in range(3):
        item = queue.flag(wrong, visitor=f"v{n}", category="wrong")
    urgent = queue.flag(offensive, visitor="v9", category="offensive")

    assert item.priority == 0 and urgent.priority == 0


def test_flags_need_a_story_that_is_being_served(queue: ReviewQueue, db_session: Session) -> None:
    with pytest.raises(ReviewError):
        queue.flag(uuid.uuid4(), visitor="v1", category="wrong")


def test_reviewers_score_comment_and_the_verdict_follows(
    queue: ReviewQueue, db_session: Session
) -> None:
    story = add_story(db_session)
    item = queue.escalate(
        str(story), evaluate("qso_story", automatic("qso_story", **{"story.contract": 0}))
    )
    assert item is not None

    human = [
        CriterionScore(criterion=c.id, score=c.top, scorer="ignored")
        for c in RUBRIC.for_output("qso_story")
        if c.method == "human"
    ]
    # The code's contract failure stands until a reviewer overrides it.
    assert queue.score(item.id, reviewer="kelly", scores=human).verdict == "fail"
    override = [CriterionScore(criterion="story.contract", score=1, scorer="x")]
    evaluation = queue.score(item.id, reviewer="kelly", scores=override, comment="False alarm")

    assert evaluation.verdict == "pass"
    detail = queue.detail(item.id)
    assert detail.item.verdict == "pass"
    assert {s.scorer for s in detail.evaluation.scores} == {"kelly", "code"}
    assert detail.annotations[-1].comment == "False alarm"


def test_bad_scores_are_rejected_before_anything_is_stored(
    queue: ReviewQueue, db_session: Session
) -> None:
    item = queue.enqueue("forecast", "persistence-v2", "manual")

    with pytest.raises(ValueError, match="not a forecast criterion"):
        queue.score(
            item.id,
            reviewer="kelly",
            scores=[CriterionScore(criterion="story.contract", score=1, scorer="k")],
        )
    with pytest.raises(ReviewError, match="at least one score"):
        queue.score(item.id, reviewer="kelly")

    assert queue.detail(item.id).annotations == ()


def test_withdrawing_a_story_stops_it_being_served(queue: ReviewQueue, db_session: Session) -> None:
    story = add_story(db_session)
    repository = DatabaseStoryRepository(lambda: nullcontext(db_session))  # type: ignore[arg-type, return-value]
    item = queue.flag(story, visitor="v1", category="wrong")

    import asyncio

    assert asyncio.run(repository.get(story)) is not None
    resolved = queue.resolve(item.id, reviewer="kelly", outcome="withdrawn", note="Kp was 2")

    assert resolved.outcome == "withdrawn" and resolved.status == "resolved"
    assert asyncio.run(repository.get(story)) is None
    assert db_session.get(QSOStoryRecord, story).withdrawn_at is not None  # type: ignore[union-attr]
    assert queue.open_items() == []
    with pytest.raises(ReviewError, match="already resolved"):
        queue.resolve(item.id, reviewer="kelly", outcome="kept")
    # A withdrawn story can't be flagged again.
    with pytest.raises(ReviewError):
        queue.flag(story, visitor="v2", category="wrong")


def test_forecasts_are_kept_not_withdrawn(queue: ReviewQueue) -> None:
    item = queue.enqueue("forecast", "persistence-v2", "sample")

    with pytest.raises(ReviewError, match="Only QSO Stories"):
        queue.resolve(item.id, reviewer="kelly", outcome="withdrawn")
    assert queue.resolve(item.id, reviewer="kelly", outcome="kept").outcome == "kept"
    # Once resolved, the same output can be queued again.
    assert queue.enqueue("forecast", "persistence-v2", "sample").id != item.id


def test_the_command_line_workflow(
    queue: ReviewQueue, db_session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    story = add_story(db_session)

    def cli(*args: str) -> str:
        assert review_cli.main(list(args), session=db_session) == 0, capsys.readouterr().err
        return capsys.readouterr().out

    assert "No unreviewed" not in cli("sample", "--stories", "1")
    [item] = queue.open_items()
    prefix = str(item.id)[:8]

    assert prefix in cli("list")
    shown = cli("show", prefix)
    assert "Headline:" in shown and "story.claims_supported" in shown
    scored = cli(
        "score",
        prefix,
        "--reviewer",
        "kelly",
        "--set",
        "story.claims_supported=0",
        "--comment",
        "The cause is wrong",
    )
    assert "Verdict: fail" in scored
    assert "Resolved: withdrawn" in cli(
        "resolve", prefix, "--reviewer", "kelly", "--outcome", "withdrawn"
    )
    assert db_session.get(QSOStoryRecord, story).withdrawn_at is not None  # type: ignore[union-attr]
    assert "empty" in cli("list")

    assert review_cli.main(["show", "ffffffff"], session=db_session) == 1
    assert "No review item" in capsys.readouterr().err
    assert (
        review_cli.main(["score", prefix, "--reviewer", "k", "--set", "x"], session=db_session) == 1
    )


@pytest.fixture
def client(db_session: Session) -> Iterator[TestClient]:
    settings = Settings(
        radio_atlas_qso_stories_enabled=True,
        radio_atlas_visitor_hash_salt=SecretStr("test-salt-0123456789"),
    )
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = lambda: db_session
    with patch("app.api.routes.qso_stories.get_settings", return_value=settings):
        yield TestClient(app)


def test_visitors_flag_stories_through_the_api(
    client: TestClient, queue: ReviewQueue, db_session: Session
) -> None:
    story = add_story(db_session)
    url = f"/api/v1/qso-stories/{story}/flags"

    response = client.post(url, json={"category": "wrong", "comment": " Kp was 2 "})
    client.post(url, json={"category": "wrong"})  # Same visitor: ignored.

    assert response.status_code == 202
    assert response.json()["received"] is True
    [item] = queue.open_items()
    assert item.flags == 1 and item.output_ref == str(story)
    [flag] = queue.detail(item.id).flags
    assert flag.comment == "Kp was 2"
    assert len(db_session.get(ReviewItemRecord, item.id).reasons) == 1  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "body",
    [
        {"category": "spam"},
        {"category": "wrong", "comment": "x" * 501},
        {"category": "wrong", "x": 1},
    ],
)
def test_bad_flags_are_rejected(
    client: TestClient, db_session: Session, body: dict[str, object]
) -> None:
    story = add_story(db_session)

    assert client.post(f"/api/v1/qso-stories/{story}/flags", json=body).status_code == 422


def test_flagging_a_missing_story_is_404(client: TestClient) -> None:
    response = client.post(f"/api/v1/qso-stories/{uuid.uuid4()}/flags", json={"category": "wrong"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "qso_story_not_found"


def test_flags_are_off_when_stories_are(db_session: Session) -> None:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    with patch(
        "app.api.routes.qso_stories.get_settings",
        return_value=Settings(radio_atlas_qso_stories_enabled=False),
    ):
        response = TestClient(app).post(
            f"/api/v1/qso-stories/{uuid.uuid4()}/flags", json={"category": "wrong"}
        )

    assert response.status_code == 503
