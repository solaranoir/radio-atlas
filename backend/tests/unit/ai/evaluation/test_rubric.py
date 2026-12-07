"""The evaluation rubric (Story 7.1)."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.ai.evaluation.rubric import (
    RUBRIC,
    Criterion,
    CriterionScore,
    Level,
    Rubric,
    by_dimension,
    evaluate,
    render,
)

DOC = Path(__file__).parents[4] / "docs" / "architecture" / "Evaluation_Rubric.md"


def top(output: str, *, method: str | None = None) -> list[CriterionScore]:
    """Every criterion for an output at its best level."""

    return [
        CriterionScore(criterion=c.id, score=c.top, scorer="code")
        for c in RUBRIC.for_output(output)  # type: ignore[arg-type]
        if method is None or c.method == method
    ]


def with_score(scores: list[CriterionScore], criterion: str, score: int) -> list[CriterionScore]:
    return [*scores, CriterionScore(criterion=criterion, score=score, scorer="reviewer-1")]


def test_every_dimension_the_story_asks_for_is_covered() -> None:
    story = {c.dimension for c in RUBRIC.for_output("qso_story")}
    forecast = {c.dimension for c in RUBRIC.for_output("forecast")}

    assert story == {"groundedness", "clarity", "usefulness"}
    assert "calibration" in forecast
    # Groundedness can't be passed on unchecked facts: its automatic check is critical.
    assert RUBRIC.criterion("story.facts_grounded").critical
    assert RUBRIC.criterion("story.facts_grounded").method == "automatic"


def test_a_story_scored_well_on_everything_passes() -> None:
    evaluation = evaluate("qso_story", top("qso_story"))

    assert evaluation.verdict == "pass"
    assert evaluation.score == 1
    assert evaluation.missing == () and evaluation.reasons == ()
    assert evaluation.rubric == "rubric-v1"


def test_a_critical_failure_fails_whatever_else() -> None:
    evaluation = evaluate("qso_story", with_score(top("qso_story"), "story.facts_grounded", 0))

    assert evaluation.verdict == "fail"
    assert evaluation.score is not None and evaluation.score > 0.8
    assert evaluation.reasons == (
        "Critical: story.facts_grounded: A fact is missing from the evidence it cites",
    )


def test_a_zero_on_a_minor_criterion_asks_for_review() -> None:
    evaluation = evaluate("qso_story", with_score(top("qso_story"), "story.operating_value", 0))

    assert evaluation.verdict == "review"
    assert evaluation.reasons == ("story.operating_value: No",)


def test_middling_scores_ask_for_review_and_low_ones_fail() -> None:
    middling = [
        CriterionScore(criterion=c.id, score=1, scorer="r") for c in RUBRIC.for_output("qso_story")
    ]
    weak = with_score(
        [s for s in middling if s.criterion not in ("story.what_and_why",)],
        "story.what_and_why",
        1,
    )

    # Pass/fail criteria at 1 are full marks; three-level ones at 1 are half.
    assert evaluate("qso_story", middling).verdict == "review"
    assert evaluate("qso_story", weak).verdict == "review"
    low = [
        CriterionScore(criterion=c.id, score=c.top if c.critical else 0, scorer="r")
        for c in RUBRIC.for_output("qso_story")
    ]
    low = [
        s if s.criterion != "story.claims_supported" else s.model_copy(update={"score": 1})
        for s in low
    ]
    evaluation = evaluate("qso_story", low)
    assert evaluation.verdict == "fail"
    assert evaluation.reasons[-1].startswith("Overall 0.")


def test_automatic_scores_alone_are_incomplete_until_a_person_reviews() -> None:
    automatic = evaluate("qso_story", top("qso_story", method="automatic"))
    forecast = evaluate("forecast", top("forecast", method="automatic"))

    assert automatic.verdict == "incomplete"
    assert "story.claims_supported" in automatic.missing
    assert forecast.verdict == "incomplete"
    assert forecast.missing == ("forecast.explained", "forecast.honest_refusals")
    # Unless only automatic criteria are required (e.g. a nightly report).
    assert (
        evaluate("forecast", top("forecast", method="automatic"), required=["automatic"]).verdict
        == "pass"
    )


def test_a_zero_asks_for_review_before_everything_is_scored() -> None:
    scores = [
        CriterionScore(criterion="forecast.skill", score=2, scorer="code"),
        CriterionScore(criterion="forecast.range_coverage", score=0, scorer="code"),
    ]

    evaluation = evaluate("forecast", scores)

    assert evaluation.verdict == "review"
    assert "forecast.explained" in evaluation.missing


def test_nothing_scored_is_incomplete() -> None:
    evaluation = evaluate("forecast", [])

    assert evaluation.verdict == "incomplete" and evaluation.score is None


def test_a_later_score_replaces_an_earlier_one() -> None:
    scores = with_score(top("qso_story"), "story.plain_language", 0)
    scores = with_score(scores, "story.plain_language", 2)

    evaluation = evaluate("qso_story", scores)

    assert evaluation.verdict == "pass"
    assert len(evaluation.scores) == len(RUBRIC.for_output("qso_story"))


def test_scores_must_fit_the_rubric() -> None:
    with pytest.raises(ValueError, match="scored 0 to 1, not 2"):
        evaluate("qso_story", [CriterionScore(criterion="story.contract", score=2, scorer="r")])
    with pytest.raises(ValueError, match="not a forecast criterion"):
        evaluate("forecast", [CriterionScore(criterion="story.contract", score=1, scorer="r")])


def test_weights_count() -> None:
    # forecast.skill (weight 2) at half, forecast.range_coverage (weight 1) at full.
    scores = [
        CriterionScore(criterion="forecast.skill", score=1, scorer="code"),
        CriterionScore(criterion="forecast.range_coverage", score=2, scorer="code"),
    ]

    evaluation = evaluate("forecast", scores)

    assert evaluation.score == pytest.approx((2 * 0.5 + 1) / 3)
    assert by_dimension(evaluation) == {"calibration": pytest.approx(2 / 3)}


def test_rubric_definitions_are_checked() -> None:
    with pytest.raises(ValidationError, match="scored 0, 1, 2"):
        Criterion(
            id="story.bad",
            output="qso_story",
            dimension="clarity",
            question="?",
            method="human",
            levels=(Level(score=1, meaning="a"), Level(score=2, meaning="b")),
        )
    criterion = RUBRIC.criteria[0]
    with pytest.raises(ValidationError, match="unique"):
        Rubric(version="x", criteria=(criterion, criterion))


def test_the_document_shows_the_rubric_in_code() -> None:
    assert render() in DOC.read_text(), "Regenerate the criteria tables with render()"
