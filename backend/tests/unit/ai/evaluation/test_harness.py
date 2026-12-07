"""The automated evaluation harness (Story 7.2): scoring, regression and reports."""

import json
from typing import Any

import pytest

from app.ai.evaluation.harness import (
    Recorded,
    Result,
    compare,
    confidence_ordered,
    evaluate_forecast,
    evaluate_recorded,
    evaluate_story,
    expected_calibration_error,
    render_comparison,
    score_forecast,
    story_output,
    summarize,
)
from app.ai.evaluation.rubric import CriterionScore, evaluate
from app.forecast.backtest import ModelScore, Reliability
from tests.unit.ai.stories.test_story_contract import evidence, output, sections, story

OK_CONTEXT: tuple[str, str, list[int]] = (
    "context",
    "The Kp index measures geomagnetic disturbance.",
    [],
)


def scores_of(result: Result) -> dict[str, int]:
    return {s.criterion: s.score for s in result.evaluation.scores}


# QSO Stories


def test_a_stored_story_round_trips_to_the_models_shape() -> None:
    stored = story()

    back = story_output(stored)

    assert [s.citations for s in back.sections] == [(1,), (2, 1), ()]
    assert back.headline == stored.headline


def test_a_good_story_passes_the_automatic_criteria() -> None:
    result = evaluate_story(story())

    assert scores_of(result) == {"story.contract": 1, "story.facts_grounded": 1}
    assert result.evaluation.verdict == "pass"
    assert result.version == "qso_story@1"
    assert result.subject == evidence().fingerprint()
    assert result.metrics == {"model": "claude-haiku-5-5"}


def test_a_fact_missing_from_its_evidence_fails_critically() -> None:
    made_up = sections(
        ("observation", "20m FT8 had about 40,000 reports.", [1]),
        ("explanation", "Kp reached 7 at 14:40 UTC.", [2]),
        OK_CONTEXT,
    )

    result = evaluate_story(story(sections=made_up))

    assert scores_of(result) == {"story.contract": 1, "story.facts_grounded": 0}
    assert result.evaluation.verdict == "fail"
    grounded = next(s for s in result.evaluation.scores if s.criterion == "story.facts_grounded")
    assert grounded.note is not None and "40000" in grounded.note


def recorded(text: str, ref: str = "r1", template: str = "qso_story@1") -> Recorded:
    return Recorded(ref=ref, template=template, model="mock", bundle=evidence(), output=text)


def test_a_recorded_reply_is_scored_like_a_story() -> None:
    result = evaluate_recorded(recorded(json.dumps(output())))

    assert result.evaluation.verdict == "pass"
    assert result.ref == "r1"


def test_a_recorded_reply_that_breaks_the_contract_fails() -> None:
    result = evaluate_recorded(
        recorded(json.dumps(output(confidence="high", enough_evidence=False)))
    )

    assert scores_of(result)["story.contract"] == 0
    assert result.evaluation.verdict == "fail"


def test_a_reply_citing_evidence_it_wasnt_shown_cant_be_grounded() -> None:
    bad = sections(
        ("observation", "20m FT8 had 41,230 reports.", [9]),
        ("explanation", "Kp reached 7 at 14:40 UTC.", [2]),
        OK_CONTEXT,
    )

    result = evaluate_recorded(recorded(json.dumps(output(sections=bad))))

    assert scores_of(result) == {"story.contract": 0, "story.facts_grounded": 0}


def test_a_reply_that_isnt_json_fails_both_criteria() -> None:
    result = evaluate_recorded(recorded("Sorry, I can't help with that."))

    assert scores_of(result) == {"story.contract": 0, "story.facts_grounded": 0}
    assert result.evaluation.verdict == "fail"


# Forecasts


def model_score(**overrides: Any) -> ModelScore:
    data: dict[str, Any] = {
        "model": "seasonal_baseline",
        "forecasts": 10,
        "hours": 240,
        "brier": 0.12,
        "skill": 0.2,
        "base_rate": 0.3,
        "reliability": (
            Reliability(0.0, 0.1, 100, 0.05, 0.06),
            Reliability(0.6, 0.7, 100, 0.65, 0.62),
        ),
        "range_hours": 200,
        "range_coverage": 0.82,
        "stated_coverage": 0.84,
        "by_level": {
            "high": {"hours": 100, "brier": 0.08, "range_coverage": None, "stated_coverage": None},
            "medium": {"hours": 80, "brier": 0.12, "range_coverage": None, "stated_coverage": None},
            "low": {"hours": 60, "brier": 0.2, "range_coverage": None, "stated_coverage": None},
        },
        "unavailable": {},
    }
    data.update(overrides)
    return ModelScore(**data)


def test_calibration_error_is_hour_weighted() -> None:
    score = model_score(
        reliability=(Reliability(0, 0.1, 300, 0.05, 0.05), Reliability(0.9, 1, 100, 0.9, 0.5))
    )

    assert expected_calibration_error(score) == pytest.approx(0.1)
    assert expected_calibration_error(model_score(reliability=())) is None


def test_a_well_calibrated_skilful_model_passes() -> None:
    result = evaluate_forecast(model_score(), version="seasonal-v2")

    assert scores_of(result) == {
        "forecast.skill": 2,
        "forecast.reliability": 2,
        "forecast.range_coverage": 2,
        "forecast.confidence_ordered": 1,
    }
    assert result.evaluation.verdict == "pass"
    assert result.ref == "seasonal_baseline@seasonal-v2"
    assert result.metrics["expected_calibration_error"] == pytest.approx(0.02)


@pytest.mark.parametrize(
    ("skill", "level"), [(-0.1, 0), (0.0, 0), (0.05, 1), (0.149, 1), (0.15, 2), (0.4, 2)]
)
def test_skill_levels(skill: float, level: int) -> None:
    scores, _ = score_forecast(model_score(skill=skill))

    assert next(s.score for s in scores if s.criterion == "forecast.skill") == level


@pytest.mark.parametrize(("gap", "level"), [(0.03, 2), (0.05, 2), (0.08, 1), (0.1, 1), (0.2, 0)])
def test_range_coverage_levels(gap: float, level: int) -> None:
    scores, _ = score_forecast(model_score(range_coverage=0.8 - gap, stated_coverage=0.8))

    assert next(s.score for s in scores if s.criterion == "forecast.range_coverage") == level


def test_no_better_than_persistence_fails_critically() -> None:
    result = evaluate_forecast(model_score(skill=-0.02), version="v1")

    assert result.evaluation.verdict == "fail"
    assert result.evaluation.reasons[0].startswith("Critical: forecast.skill")


def test_confidence_must_get_worse_from_high_to_low() -> None:
    swapped = model_score(
        by_level={
            "high": {"hours": 100, "brier": 0.2},
            "medium": {"hours": 100, "brier": 0.1},
        }
    )

    assert confidence_ordered(model_score()) is True
    assert confidence_ordered(swapped) is False


def test_levels_with_too_few_hours_arent_compared() -> None:
    thin = model_score(
        by_level={"high": {"hours": 100, "brier": 0.2}, "medium": {"hours": 5, "brier": 0.1}}
    )

    assert confidence_ordered(thin) is None
    scores, metrics = score_forecast(thin)
    assert "forecast.confidence_ordered" not in {s.criterion for s in scores}
    assert metrics["confidence_ordered"] is None


def test_the_reference_model_has_no_skill_and_is_incomplete() -> None:
    result = evaluate_forecast(model_score(model="persistence", skill=None), version="v1")

    assert result.evaluation.verdict == "incomplete"
    assert result.evaluation.missing == ("forecast.skill",)
    assert result.metrics["reference"] is False


def test_the_reference_model_is_marked() -> None:
    result = evaluate_forecast(
        model_score(model="persistence", skill=None), version="v1", reference=True
    )

    assert result.metrics["reference"] is True


# Regression across versions


def result(version: str, subject: str, contract: int, grounded: int) -> Result:
    scores = [
        CriterionScore(criterion="story.contract", score=contract, scorer="code"),
        CriterionScore(criterion="story.facts_grounded", score=grounded, scorer="code"),
    ]
    return Result(
        output="qso_story",
        ref=f"{version}-{subject}",
        subject=subject,
        version=version,
        evaluation=evaluate("qso_story", scores, required=("automatic",)),
    )


def test_a_version_summary() -> None:
    summary = summarize([result("t@1", "a", 1, 1), result("t@1", "b", 1, 0)])

    assert summary.outputs == 2
    assert summary.pass_rate == 0.5
    assert summary.verdicts == {"pass": 1, "fail": 1}
    assert summary.criteria == {"story.contract": 1.0, "story.facts_grounded": 0.5}


def test_summarize_takes_one_version() -> None:
    with pytest.raises(ValueError, match="one version"):
        summarize([result("t@1", "a", 1, 1), result("t@2", "a", 1, 1)])


def test_an_equal_or_better_candidate_is_not_a_regression() -> None:
    results = [
        result("t@1", "a", 1, 1),
        result("t@1", "b", 1, 0),
        result("t@2", "a", 1, 1),
        result("t@2", "b", 1, 1),
    ]

    comparison = compare(results, "t@1", "t@2")

    assert not comparison.regressed
    assert comparison.matched == 2
    assert comparison.better == 1
    assert comparison.worse == ()


def test_a_newly_ungrounded_output_is_a_regression() -> None:
    results = [
        *(result("t@1", s, 1, 1) for s in "abcdefghij"),
        *(result("t@2", s, 1, 1) for s in "abcdefghi"),
        result("t@2", "j", 1, 0),
    ]

    comparison = compare(results, "t@1", "t@2")

    assert comparison.regressed
    assert comparison.worse == (("j", "pass", "fail"),)
    assert comparison.regressions == (
        "Pass rate fell from 100% to 90%",
        "story.facts_grounded fell from 1.00 to 0.90",
        "1 output(s) passed under t@1 and fail under t@2",
    )


def test_small_drops_on_different_evidence_are_within_tolerance() -> None:
    old = [result("t@1", f"a{n}", 1, 1) for n in range(40)]
    new = [result("t@2", f"b{n}", 1, 1) for n in range(39)] + [result("t@2", "b39", 1, 0)]

    comparison = compare(old + new, "t@1", "t@2")

    assert comparison.matched == 0
    assert not comparison.regressed


def test_comparing_needs_results_for_both_versions() -> None:
    with pytest.raises(ValueError, match="No results for t@2"):
        compare([result("t@1", "a", 1, 1)], "t@1", "t@2")


def test_the_comparison_report() -> None:
    results = [result("t@1", "abcdef0123456789", 1, 1), result("t@2", "abcdef0123456789", 0, 1)]

    report = render_comparison(compare(results, "t@1", "t@2"))

    assert report.startswith("## t@2 against t@1\n\n**Regression**\n")
    assert "| Pass rate | 100% | 0% |" in report
    assert "| `story.contract` | 1.00 | 0.00 |" in report
    assert "- `abcdef012345`: pass → fail" in report
