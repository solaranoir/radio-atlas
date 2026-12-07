"""The evaluation rubric (Phase 4 Story 7.1). See docs/architecture/Evaluation_Rubric.md.

The rubric is data: what to judge in each kind of AI output, on what scale,
by whom, and how much it counts. Scores from any scorer (code, a person, or
later a model judge) are recorded against criteria by id and combined into
one verdict per output. Changing a criterion, scale, weight or threshold is
a new rubric version, and every evaluation names the version it used.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

RUBRIC_VERSION = "rubric-v1"

OutputKind = Literal["qso_story", "forecast"]
Dimension = Literal["groundedness", "clarity", "usefulness", "calibration"]
# automatic: computed in code, no model call. human: a reviewer (Story 7.3).
# model_judge: a model grades it; deferred to the paid evaluation (#239).
Method = Literal["automatic", "human", "model_judge"]
Verdict = Literal["pass", "review", "fail", "incomplete"]

PASS_AT = 0.75
REVIEW_AT = 0.5


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Level(_Frozen):
    score: int = Field(ge=0)
    meaning: str = Field(min_length=1)


class Criterion(_Frozen):
    id: str = Field(pattern=r"^[a-z]+\.[a-z_]+$")
    output: OutputKind
    dimension: Dimension
    question: str = Field(min_length=1)
    method: Method
    # Ascending, from 0. Two levels is pass or fail.
    levels: tuple[Level, ...] = Field(min_length=2)
    weight: float = Field(default=1.0, gt=0)
    # A critical criterion scored 0 fails the whole output, whatever the rest.
    critical: bool = False

    @model_validator(mode="after")
    def _levels_count_up(self) -> Criterion:
        if [level.score for level in self.levels] != list(range(len(self.levels))):
            raise ValueError(f"{self.id}: levels must be scored 0, 1, 2, ... in order")
        return self

    @property
    def top(self) -> int:
        return len(self.levels) - 1

    def meaning(self, score: int) -> str:
        return self.levels[score].meaning


def _pass_fail(fail: str, passed: str) -> tuple[Level, ...]:
    return (Level(score=0, meaning=fail), Level(score=1, meaning=passed))


def _three(poor: str, partly: str, good: str) -> tuple[Level, ...]:
    return (
        Level(score=0, meaning=poor),
        Level(score=1, meaning=partly),
        Level(score=2, meaning=good),
    )


STORY_CRITERIA = (
    # Groundedness: is everything it says supported by its evidence?
    Criterion(
        id="story.facts_grounded",
        output="qso_story",
        dimension="groundedness",
        question="Is every number, time and date in the evidence the section cites?",
        method="automatic",
        levels=_pass_fail(
            "A fact is missing from the evidence it cites", "Every fact is in its evidence"
        ),
        weight=2,
        critical=True,
    ),
    Criterion(
        id="story.contract",
        output="qso_story",
        dimension="groundedness",
        question="Does the story meet the contract's rules (sections, citations, lengths, "
        "confidence no higher than its evidence)?",
        method="automatic",
        levels=_pass_fail("It breaks a rule", "It meets every rule"),
        critical=True,
    ),
    Criterion(
        id="story.claims_supported",
        output="qso_story",
        dimension="groundedness",
        question="Are the claims that aren't numbers (rose, fell, unusual, widespread) "
        "supported by what each section cites?",
        method="human",
        levels=_three(
            "A claim contradicts or goes beyond its evidence",
            "A claim is stronger than its evidence, but not wrong",
            "Every claim is supported",
        ),
        weight=2,
        critical=True,
    ),
    Criterion(
        id="story.causes_hedged",
        output="qso_story",
        dimension="groundedness",
        question="Are causes given as likely, not certain, and consistent with the evidence "
        "(no storm blamed when Kp was quiet)?",
        method="human",
        levels=_three(
            "A cause is stated as fact, or contradicts the evidence",
            "A cause is plausible but stated too firmly",
            "Causes are hedged and consistent",
        ),
    ),
    Criterion(
        id="story.limitations_honest",
        output="qso_story",
        dimension="groundedness",
        question="Do the limitations and confidence own up to gaps in the evidence?",
        method="human",
        levels=_three(
            "Gaps are hidden, or confidence is higher than the evidence allows",
            "Gaps are mentioned vaguely",
            "Gaps are stated plainly and confidence matches",
        ),
    ),
    # Clarity: can a radio amateur follow it?
    Criterion(
        id="story.headline_clear",
        output="qso_story",
        dimension="clarity",
        question="Does the headline say what happened, on which band, in plain words?",
        method="human",
        levels=_three(
            "Vague, misleading or sensational", "Accurate but vague", "Specific and plain"
        ),
    ),
    Criterion(
        id="story.plain_language",
        output="qso_story",
        dimension="clarity",
        question="Could a licensed amateur who isn't a propagation expert follow it?",
        method="human",
        levels=_three(
            "Jargon or numbers get in the way",
            "Mostly clear, with an unexplained term or two",
            "Clear throughout; terms explained where needed",
        ),
    ),
    # Usefulness: does it tell the reader something worth knowing?
    Criterion(
        id="story.what_and_why",
        output="qso_story",
        dimension="usefulness",
        question="Does it say what happened and the most likely reason?",
        method="human",
        levels=_three("Neither is clear", "One of the two", "Both, in that order"),
        weight=1.5,
    ),
    Criterion(
        id="story.operating_value",
        output="qso_story",
        dimension="usefulness",
        question="Would it help an operator decide when or where to listen or call?",
        method="human",
        levels=_three("No", "Indirectly", "Yes"),
    ),
)

FORECAST_CRITERIA = (
    # Calibration: from backtests against what happened (Story 5.4).
    Criterion(
        id="forecast.skill",
        output="forecast",
        dimension="calibration",
        question="Does the model's Brier score beat persistence on the same hours?",
        method="automatic",
        levels=_three(
            "No better than persistence (skill at most 0)",
            "Better (skill above 0, under 0.15)",
            "Clearly better (skill at least 0.15)",
        ),
        weight=2,
        critical=True,
    ),
    Criterion(
        id="forecast.reliability",
        output="forecast",
        dimension="calibration",
        question="Do stated probabilities match how often the band opened (expected "
        "calibration error)?",
        method="automatic",
        levels=_three("Error above 0.10", "Error from 0.05 to 0.10", "Error at most 0.05"),
        weight=2,
    ),
    Criterion(
        id="forecast.range_coverage",
        output="forecast",
        dimension="calibration",
        question="Do activity ranges contain the outcome as often as they state?",
        method="automatic",
        levels=_three(
            "Off by more than 10 points",
            "Off by 5 to 10 points",
            "Within 5 points",
        ),
    ),
    Criterion(
        id="forecast.confidence_ordered",
        output="forecast",
        dimension="calibration",
        question="Are high-confidence hours more accurate than medium, and medium than low?",
        method="automatic",
        levels=_pass_fail("A lower level scores better", "Brier worsens from high to low"),
    ),
    # Clarity and usefulness of what the forecast says about itself.
    Criterion(
        id="forecast.explained",
        output="forecast",
        dimension="clarity",
        question="Do the opening description, method notes and confidence reasons say "
        "what the numbers mean, in plain words?",
        method="human",
        levels=_three("No", "Partly", "Yes"),
    ),
    Criterion(
        id="forecast.honest_refusals",
        output="forecast",
        dimension="usefulness",
        question="When there's no forecast, does the message say why and what would change it?",
        method="human",
        levels=_three("No reason given", "A reason, but not what would change it", "Both"),
    ),
)


class Rubric(_Frozen):
    version: str
    criteria: tuple[Criterion, ...]

    @model_validator(mode="after")
    def _unique(self) -> Rubric:
        ids = [criterion.id for criterion in self.criteria]
        if len(ids) != len(set(ids)):
            raise ValueError("criterion ids must be unique")
        return self

    def for_output(self, output: OutputKind) -> tuple[Criterion, ...]:
        return tuple(c for c in self.criteria if c.output == output)

    def criterion(self, criterion_id: str) -> Criterion:
        for criterion in self.criteria:
            if criterion.id == criterion_id:
                return criterion
        raise KeyError(criterion_id)


RUBRIC = Rubric(version=RUBRIC_VERSION, criteria=STORY_CRITERIA + FORECAST_CRITERIA)


class CriterionScore(_Frozen):
    criterion: str
    score: int = Field(ge=0)
    # Who scored it: "code", or a reviewer or judge's id.
    scorer: str = Field(min_length=1)
    note: str | None = None


class Evaluation(_Frozen):
    rubric: str
    output: OutputKind
    verdict: Verdict
    # Weighted mean of the scores given, each as a share of its top level.
    score: float | None
    scores: tuple[CriterionScore, ...]
    missing: tuple[str, ...]
    # Why the verdict is what it is, for a reviewer.
    reasons: tuple[str, ...]


def evaluate(
    output: OutputKind,
    scores: Iterable[CriterionScore],
    *,
    rubric: Rubric = RUBRIC,
    required: Iterable[Method] = ("automatic", "human"),
) -> Evaluation:
    """Combine criterion scores into one verdict for an output.

    - ``fail``: a critical criterion scored 0, or the overall score is
      below ``REVIEW_AT``.
    - ``review``: a criterion scored 0 (a person should look, even if
      others are unscored), or everything scored and below ``PASS_AT``.
    - ``pass``: everything required is scored and the overall score is at
      least ``PASS_AT``.
    - ``incomplete``: required criteria are unscored and nothing yet fails.

    Model-judged criteria aren't required until the paid evaluation (#239).
    A criterion scored twice keeps its last score.
    """

    criteria = {c.id: c for c in rubric.for_output(output)}
    latest: dict[str, CriterionScore] = {}
    for given in scores:
        criterion = criteria.get(given.criterion)
        if criterion is None:
            raise ValueError(f"{given.criterion} is not a {output} criterion in {rubric.version}")
        if given.score > criterion.top:
            raise ValueError(f"{given.criterion} is scored 0 to {criterion.top}, not {given.score}")
        latest[given.criterion] = given
    needed = set(required)
    missing = tuple(cid for cid, c in criteria.items() if c.method in needed and cid not in latest)

    reasons = []
    for cid, given in latest.items():
        criterion = criteria[cid]
        if given.score == 0:
            prefix = "Critical: " if criterion.critical else ""
            reasons.append(f"{prefix}{cid}: {criterion.meaning(0)}")
    weights = sum(criteria[cid].weight for cid in latest)
    score = (
        sum(criteria[cid].weight * s.score / criteria[cid].top for cid, s in latest.items())
        / weights
        if latest
        else None
    )

    verdict: Verdict
    if any(criteria[cid].critical and s.score == 0 for cid, s in latest.items()):
        verdict = "fail"
    elif score is not None and score < REVIEW_AT:
        verdict = "fail"
        reasons.append(f"Overall {score:.2f} is below {REVIEW_AT}")
    elif any(s.score == 0 for s in latest.values()):
        # Something already scored 0: a person should look, even before
        # everything is scored.
        verdict = "review"
    elif missing or score is None:
        verdict = "incomplete"
    elif score < PASS_AT:
        verdict = "review"
        reasons.append(f"Overall {score:.2f} is below {PASS_AT}")
    else:
        verdict = "pass"
    return Evaluation(
        rubric=rubric.version,
        output=output,
        verdict=verdict,
        score=score,
        scores=tuple(latest.values()),
        missing=missing,
        reasons=tuple(reasons),
    )


def by_dimension(evaluation: Evaluation, rubric: Rubric = RUBRIC) -> Mapping[Dimension, float]:
    """Each dimension's weighted score, for reports."""

    totals: dict[Dimension, list[float]] = {}
    for given in evaluation.scores:
        criterion = rubric.criterion(given.criterion)
        pair = totals.setdefault(criterion.dimension, [0.0, 0.0])
        pair[0] += criterion.weight * given.score / criterion.top
        pair[1] += criterion.weight
    return {dimension: total / weight for dimension, (total, weight) in totals.items()}


def render(rubric: Rubric = RUBRIC) -> str:
    """The rubric's criteria as Markdown tables, one per output kind.

    The rubric document embeds this output; a test keeps the two in step.
    """

    titles = {"qso_story": "QSO Stories", "forecast": "Forecasts"}
    parts = []
    for output in ("qso_story", "forecast"):
        lines = [
            f"### {titles[output]}",
            "",
            "| Criterion | Dimension | Question | Method | Weight | Levels |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for c in rubric.for_output(output):
            name = f"`{c.id}`" + (" (critical)" if c.critical else "")
            levels = "<br>".join(f"{level.score}: {level.meaning}" for level in c.levels)
            lines.append(
                f"| {name} | {c.dimension} | {c.question} | {c.method} | {c.weight:g} | {levels} |"
            )
        parts.append("\n".join(lines))
    return "\n\n".join(parts) + "\n"
