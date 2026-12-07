"""The automated evaluation harness (Phase 4 Story 7.2).

Scores AI outputs against the rubric's automatic criteria, with no model
calls (ADR-011), and stores the results:

- **QSO Stories**: the contract check (``story.contract``) and fact
  grounding (``story.facts_grounded``), the same rules a story passed when
  it was generated, re-run so stories made under older rules are caught.
- **Recorded outputs**: a model's raw reply with the evidence it was
  shown, scored the same way. This is how template versions are compared
  without calling a model: record outputs once (the mock provider, a local
  model, or the paid run in #239) and score them here.
- **Forecasts**: calibration against outcomes from a backtest (Story 5.4):
  skill against persistence, reliability, range coverage, and whether
  confidence levels are ordered.
- **Regression scoring**: two versions (prompt templates, or forecast
  model versions) compared on pass rate, critical criteria and the
  outputs both versions produced for the same evidence.

Outputs that come out ``fail`` or ``review`` go to the review queue
(Story 7.3). See docs/architecture/Evaluation_Harness.md.
"""

from __future__ import annotations

import json
import statistics
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.evaluation.review import ReviewQueue
from app.ai.evaluation.rubric import (
    RUBRIC,
    CriterionScore,
    Evaluation,
    OutputKind,
    Rubric,
    Verdict,
    evaluate,
)
from app.ai.evidence.models import EvidenceBundle
from app.ai.stories.grounding import ground
from app.ai.stories.models import (
    QSOStory,
    StoryContractError,
    StoryOutput,
    check_story,
)
from app.forecast.backtest import ModelScore
from app.infrastructure.database.models import (
    EvaluationResultRecord,
    EvidenceBundleRecord,
    QSOStoryRecord,
)

SCORER = "code"
# The forecast model skill is measured against (Story 5.4).
REFERENCE_MODEL = "persistence"

# Forecast thresholds, as the rubric's levels state them.
SKILL_CLEARLY_BETTER = 0.15
RELIABILITY_GOOD = 0.05
RELIABILITY_FAIR = 0.10
COVERAGE_GOOD = 0.05
COVERAGE_FAIR = 0.10
# A confidence level needs this many scored hours to be compared.
MIN_LEVEL_HOURS = 30

# Regression: a drop larger than this in a pass rate or a criterion's mean
# score is a regression.
TOLERANCE = 0.05
VERDICT_RANK: dict[Verdict, int] = {"fail": 0, "review": 1, "incomplete": 2, "pass": 3}


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Result(_Frozen):
    """One output's automatic evaluation."""

    output: OutputKind
    # The story id, a recording's id, or "model@version" for forecasts.
    ref: str
    # What two versions are matched on: the evidence bundle's fingerprint
    # for stories, the model name for forecasts.
    subject: str
    # The template ("qso_story@2") or forecast model version compared.
    version: str
    evaluation: Evaluation
    # The measurements behind the scores, for reports.
    metrics: dict[str, Any] = {}


# QSO Stories


def story_output(story: QSOStory) -> StoryOutput:
    """A stored story back in the model's shape, citations as evidence numbers."""

    number = {item.id: n for n, item in enumerate(story.evidence.items, start=1)}
    return StoryOutput(
        headline=story.headline,
        sections=tuple(
            {
                "kind": section.kind,
                "text": section.text,
                "citations": tuple(number[i] for i in section.citations if i in number),
            }
            for section in story.sections
        ),
        confidence=story.confidence,
        enough_evidence=story.enough_evidence,
        limitations=story.limitations,
    )


def score_story_output(output: StoryOutput, bundle: EvidenceBundle) -> list[CriterionScore]:
    """The automatic story criteria for one output and the evidence it was shown."""

    problems = check_story(output, bundle)
    scores = [
        CriterionScore(
            criterion="story.contract",
            score=0 if problems else 1,
            scorer=SCORER,
            note="; ".join(problems) or None,
        )
    ]
    count = len(bundle.items)
    if any(not 1 <= n <= count for section in output.sections for n in section.citations):
        # Grounding needs every citation to point at evidence.
        scores.append(
            CriterionScore(
                criterion="story.facts_grounded",
                score=0,
                scorer=SCORER,
                note="Cites evidence that wasn't shown, so its facts can't be checked",
            )
        )
        return scores
    grounding = ground(output, bundle)
    scores.append(
        CriterionScore(
            criterion="story.facts_grounded",
            score=1 if grounding.grounded else 0,
            scorer=SCORER,
            note="; ".join(grounding.problems) or None,
        )
    )
    return scores


def _story_result(
    scores: list[CriterionScore],
    *,
    ref: str,
    bundle: EvidenceBundle,
    version: str,
    rubric: Rubric,
    metrics: dict[str, Any],
) -> Result:
    return Result(
        output="qso_story",
        ref=ref,
        subject=bundle.fingerprint(),
        version=version,
        evaluation=evaluate("qso_story", scores, rubric=rubric, required=("automatic",)),
        metrics=metrics,
    )


def evaluate_story(story: QSOStory, *, rubric: Rubric = RUBRIC) -> Result:
    """A stored story's automatic evaluation."""

    return _story_result(
        score_story_output(story_output(story), story.evidence),
        ref=str(story.id),
        bundle=story.evidence,
        version=story.provenance.template,
        rubric=rubric,
        metrics={"model": story.provenance.model},
    )


class Recorded(_Frozen):
    """A model's raw reply, recorded with the evidence it was shown."""

    ref: str
    template: str
    model: str
    bundle: EvidenceBundle
    # Exactly what the model returned.
    output: str


def evaluate_recorded(recorded: Recorded, *, rubric: Rubric = RUBRIC) -> Result:
    """A recorded output's automatic evaluation; a reply that isn't valid JSON fails."""

    try:
        output = StoryOutput.parse(recorded.output)
    except StoryContractError as error:
        note = "; ".join(error.problems)
        scores = [
            CriterionScore(criterion="story.contract", score=0, scorer=SCORER, note=note),
            CriterionScore(
                criterion="story.facts_grounded",
                score=0,
                scorer=SCORER,
                note="The reply isn't a story, so its facts can't be checked",
            ),
        ]
    else:
        scores = score_story_output(output, recorded.bundle)
    return _story_result(
        scores,
        ref=recorded.ref,
        bundle=recorded.bundle,
        version=recorded.template,
        rubric=rubric,
        metrics={"model": recorded.model},
    )


def read_recorded(path: Path) -> list[Recorded]:
    """Recorded outputs from a JSON Lines file, one ``Recorded`` per line."""

    lines = path.read_text().splitlines()
    return [Recorded.model_validate_json(line) for line in lines if line.strip()]


# Forecasts


def expected_calibration_error(score: ModelScore) -> float | None:
    """How far stated probabilities are from how often bands opened, hour-weighted."""

    hours = sum(bin_.hours for bin_ in score.reliability)
    if not hours:
        return None
    return (
        sum(bin_.hours * abs(bin_.mean_probability - bin_.opened) for bin_ in score.reliability)
        / hours
    )


def confidence_ordered(score: ModelScore) -> bool | None:
    """Whether Brier worsens from high to medium to low; None with under two levels to compare."""

    briers = [
        level["brier"]
        for name in ("high", "medium", "low")
        if (level := score.by_level.get(name))
        and isinstance(level["hours"], int)
        and level["hours"] >= MIN_LEVEL_HOURS
        and level["brier"] is not None
    ]
    if len(briers) < 2:
        return None
    return all(a <= b for a, b in zip(briers, briers[1:], strict=False))


def _three(value: float, good: float, fair: float) -> int:
    # Rounded so a gap of exactly 5 points (0.8 - 0.75) counts as 5.
    value = round(value, 9)
    return 2 if value <= good else 1 if value <= fair else 0


def score_forecast(score: ModelScore) -> tuple[list[CriterionScore], dict[str, Any]]:
    """The automatic forecast criteria from a model's backtest, and the metrics behind them.

    A criterion the backtest can't measure (no persistence to compare
    with, no ranges, too few hours per level) is left unscored.
    """

    scores = []
    ece = expected_calibration_error(score)
    coverage_gap = (
        abs(score.range_coverage - score.stated_coverage)
        if score.range_coverage is not None and score.stated_coverage is not None
        else None
    )
    ordered = confidence_ordered(score)
    if score.skill is not None:
        level = 0 if score.skill <= 0 else 2 if score.skill >= SKILL_CLEARLY_BETTER else 1
        scores.append(
            CriterionScore(
                criterion="forecast.skill",
                score=level,
                scorer=SCORER,
                note=f"Skill against persistence {score.skill:.3f}",
            )
        )
    if ece is not None:
        scores.append(
            CriterionScore(
                criterion="forecast.reliability",
                score=_three(ece, RELIABILITY_GOOD, RELIABILITY_FAIR),
                scorer=SCORER,
                note=f"Expected calibration error {ece:.3f}",
            )
        )
    if coverage_gap is not None:
        scores.append(
            CriterionScore(
                criterion="forecast.range_coverage",
                score=_three(coverage_gap, COVERAGE_GOOD, COVERAGE_FAIR),
                scorer=SCORER,
                note=f"Ranges held {score.range_coverage:.0%} of outcomes, "
                f"stated {score.stated_coverage:.0%}",
            )
        )
    if ordered is not None:
        scores.append(
            CriterionScore(
                criterion="forecast.confidence_ordered",
                score=1 if ordered else 0,
                scorer=SCORER,
            )
        )
    metrics = {
        "hours": score.hours,
        "brier": score.brier,
        "skill": score.skill,
        "expected_calibration_error": ece,
        "range_coverage": score.range_coverage,
        "stated_coverage": score.stated_coverage,
        "confidence_ordered": ordered,
    }
    return scores, metrics


def evaluate_forecast(
    score: ModelScore, *, version: str, reference: bool = False, rubric: Rubric = RUBRIC
) -> Result:
    """A forecast model's automatic evaluation from its backtest.

    ``reference`` marks the model skill is measured against (persistence).
    """

    scores, metrics = score_forecast(score)
    metrics["reference"] = reference
    return Result(
        output="forecast",
        ref=f"{score.model}@{version}",
        subject=score.model,
        version=version,
        evaluation=evaluate("forecast", scores, rubric=rubric, required=("automatic",)),
        metrics=metrics,
    )


# Regression scoring across versions


@dataclass(frozen=True)
class VersionSummary:
    version: str
    outputs: int
    verdicts: dict[str, int]
    pass_rate: float
    mean_score: float | None
    # Each criterion's mean score as a share of its top level.
    criteria: dict[str, float]


def summarize(results: Sequence[Result], rubric: Rubric = RUBRIC) -> VersionSummary:
    """One version's results, summed up. ``results`` must share a version."""

    versions = {result.version for result in results}
    if len(versions) != 1:
        raise ValueError(f"summarize takes one version's results, got {sorted(versions)}")
    verdicts = Counter[str](result.evaluation.verdict for result in results)
    by_criterion: dict[str, list[float]] = {}
    for result in results:
        for given in result.evaluation.scores:
            top = rubric.criterion(given.criterion).top
            by_criterion.setdefault(given.criterion, []).append(given.score / top)
    scored = [r.evaluation.score for r in results if r.evaluation.score is not None]
    return VersionSummary(
        version=versions.pop(),
        outputs=len(results),
        verdicts=dict(verdicts),
        pass_rate=verdicts["pass"] / len(results),
        mean_score=statistics.fmean(scored) if scored else None,
        criteria={cid: statistics.fmean(values) for cid, values in sorted(by_criterion.items())},
    )


@dataclass(frozen=True)
class Comparison:
    baseline: VersionSummary
    candidate: VersionSummary
    # Evidence (or models) both versions were scored on.
    matched: int
    # Matched outputs whose verdict got worse: (subject, baseline, candidate).
    worse: tuple[tuple[str, str, str], ...]
    better: int
    # Why the candidate counts as a regression; empty if it doesn't.
    regressions: tuple[str, ...] = field(default=())

    @property
    def regressed(self) -> bool:
        return bool(self.regressions)


def compare(
    results: Iterable[Result],
    baseline: str,
    candidate: str,
    *,
    rubric: Rubric = RUBRIC,
    tolerance: float = TOLERANCE,
) -> Comparison:
    """Compare two versions' results; flags a regression in the candidate.

    A regression is any of: the pass rate drops by more than ``tolerance``;
    a critical criterion's mean score drops by more than ``tolerance``; or
    an output that passed under the baseline fails under the candidate on
    the same evidence.
    """

    results = list(results)
    old = [r for r in results if r.version == baseline]
    new = [r for r in results if r.version == candidate]
    for name, group in ((baseline, old), (candidate, new)):
        if not group:
            raise ValueError(f"No results for {name}")
    before, after = summarize(old, rubric), summarize(new, rubric)

    # Matched on subject; with several outputs per subject, the latest of each.
    old_by = {r.subject: r for r in old}
    new_by = {r.subject: r for r in new}
    shared = sorted(old_by.keys() & new_by.keys())
    worse, better = [], 0
    for subject in shared:
        a, b = old_by[subject].evaluation.verdict, new_by[subject].evaluation.verdict
        if VERDICT_RANK[b] < VERDICT_RANK[a]:
            worse.append((subject, a, b))
        elif VERDICT_RANK[b] > VERDICT_RANK[a]:
            better += 1

    regressions = []
    if after.pass_rate < before.pass_rate - tolerance:
        regressions.append(f"Pass rate fell from {before.pass_rate:.0%} to {after.pass_rate:.0%}")
    for cid, was in before.criteria.items():
        now = after.criteria.get(cid)
        if now is not None and rubric.criterion(cid).critical and now < was - tolerance:
            regressions.append(f"{cid} fell from {was:.2f} to {now:.2f}")
    newly_failing = [s for s, a, b in worse if a == "pass" and b == "fail"]
    if newly_failing:
        regressions.append(
            f"{len(newly_failing)} output(s) passed under {baseline} and fail under {candidate}"
        )
    return Comparison(
        baseline=before,
        candidate=after,
        matched=len(shared),
        worse=tuple(worse),
        better=better,
        regressions=tuple(regressions),
    )


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def _num(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def render_comparison(comparison: Comparison) -> str:
    """A comparison as a Markdown report."""

    a, b = comparison.baseline, comparison.candidate
    lines = [
        f"## {b.version} against {a.version}",
        "",
        "**Regression**" if comparison.regressed else "**No regression**",
        "",
        *[f"- {reason}" for reason in comparison.regressions],
        *([""] if comparison.regressions else []),
        f"| | {a.version} | {b.version} |",
        "| --- | --- | --- |",
        f"| Outputs | {a.outputs} | {b.outputs} |",
        f"| Pass rate | {_pct(a.pass_rate)} | {_pct(b.pass_rate)} |",
        f"| Mean score | {_num(a.mean_score)} | {_num(b.mean_score)} |",
    ]
    for cid in sorted(a.criteria.keys() | b.criteria.keys()):
        lines.append(f"| `{cid}` | {_num(a.criteria.get(cid))} | {_num(b.criteria.get(cid))} |")
    lines += [
        "",
        f"Matched on the same evidence: {comparison.matched}; "
        f"better: {comparison.better}; worse: {len(comparison.worse)}.",
    ]
    for subject, was, now in comparison.worse:
        lines.append(f"- `{subject[:12]}`: {was} → {now}")
    return "\n".join(lines) + "\n"


# Storage


class EvaluationStore:
    """Evaluation results in the ``evaluation_results`` table."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def save(self, run_id: uuid.UUID, results: Iterable[Result]) -> int:
        count = 0
        for result in results:
            evaluation = result.evaluation
            self.session.add(
                EvaluationResultRecord(
                    id=uuid.uuid4(),
                    run_id=run_id,
                    output_kind=result.output,
                    output_ref=result.ref,
                    subject=result.subject,
                    version=result.version,
                    rubric=evaluation.rubric,
                    verdict=evaluation.verdict,
                    score=evaluation.score,
                    scores=[s.model_dump(mode="json") for s in evaluation.scores],
                    missing=list(evaluation.missing),
                    reasons=list(evaluation.reasons),
                    metrics=json.loads(json.dumps(result.metrics, default=str)),
                )
            )
            count += 1
        self.session.flush()
        return count

    def results(
        self,
        output: OutputKind,
        *,
        versions: Sequence[str] | None = None,
        run_id: uuid.UUID | None = None,
    ) -> list[Result]:
        """Stored results, oldest first, so the latest wins when matched by subject."""

        query = (
            select(EvaluationResultRecord)
            .where(EvaluationResultRecord.output_kind == output)
            .order_by(EvaluationResultRecord.created_at, EvaluationResultRecord.id)
        )
        if versions:
            query = query.where(EvaluationResultRecord.version.in_(versions))
        if run_id:
            query = query.where(EvaluationResultRecord.run_id == run_id)
        return [_result(record) for record in self.session.scalars(query)]

    def evaluated_refs(self, output: OutputKind, rubric: str) -> set[str]:
        """Outputs already evaluated under this rubric version."""

        return set(
            self.session.scalars(
                select(EvaluationResultRecord.output_ref).where(
                    EvaluationResultRecord.output_kind == output,
                    EvaluationResultRecord.rubric == rubric,
                )
            )
        )


def _result(record: EvaluationResultRecord) -> Result:
    return Result(
        output=record.output_kind,
        ref=record.output_ref,
        subject=record.subject,
        version=record.version,
        evaluation=Evaluation(
            rubric=record.rubric,
            output=record.output_kind,
            verdict=record.verdict,
            score=record.score,
            scores=tuple(CriterionScore.model_validate(s) for s in record.scores),
            missing=tuple(record.missing),
            reasons=tuple(record.reasons),
        ),
        metrics=record.metrics,
    )


# Runs


@dataclass(frozen=True)
class Run:
    id: uuid.UUID
    results: tuple[Result, ...]
    escalated: int

    @property
    def verdicts(self) -> dict[str, int]:
        return dict(Counter(r.evaluation.verdict for r in self.results))


def _finish(session: Session, results: list[Result], *, escalate: bool, rubric: Rubric) -> Run:
    run_id = uuid.uuid4()
    EvaluationStore(session).save(run_id, results)
    escalated = 0
    if escalate:
        queue = ReviewQueue(session, rubric=rubric)
        for result in results:
            # The reference model is a yardstick: reported, never queued.
            if result.metrics.get("reference"):
                continue
            if queue.escalate(result.ref, result.evaluation) is not None:
                escalated += 1
    return Run(id=run_id, results=tuple(results), escalated=escalated)


def load_stories(
    session: Session, *, templates: Sequence[str] | None = None, skip: Iterable[str] = ()
) -> list[QSOStory]:
    """Stored stories that haven't been withdrawn, oldest first."""

    query = (
        select(QSOStoryRecord.story, EvidenceBundleRecord.bundle)
        .join(
            EvidenceBundleRecord,
            EvidenceBundleRecord.fingerprint == QSOStoryRecord.bundle_fingerprint,
        )
        .where(QSOStoryRecord.withdrawn_at.is_(None))
        .order_by(QSOStoryRecord.created_at)
    )
    if templates:
        query = query.where(QSOStoryRecord.template.in_(templates))
    skipped = set(skip)
    stories = []
    for story, bundle in session.execute(query):
        if story["id"] in skipped:
            continue
        stories.append(QSOStory.model_validate({**story, "evidence": bundle}))
    return stories


def run_stories(
    session: Session,
    *,
    templates: Sequence[str] | None = None,
    again: bool = False,
    escalate: bool = True,
    rubric: Rubric = RUBRIC,
) -> Run:
    """Evaluate stored stories, store the results, and queue the ones that need a person.

    Stories already evaluated under this rubric version are skipped unless
    ``again``, so a nightly run doesn't re-queue stories a reviewer kept.
    """

    skip = () if again else EvaluationStore(session).evaluated_refs("qso_story", rubric.version)
    results = [
        evaluate_story(story, rubric=rubric)
        for story in load_stories(session, templates=templates, skip=skip)
    ]
    return _finish(session, results, escalate=escalate, rubric=rubric)


def run_recorded(session: Session, recorded: Iterable[Recorded], *, rubric: Rubric = RUBRIC) -> Run:
    """Evaluate and store recorded outputs. They were never served, so none are queued."""

    results = [evaluate_recorded(item, rubric=rubric) for item in recorded]
    return _finish(session, results, escalate=False, rubric=rubric)


def run_forecasts(
    session: Session,
    scores: Iterable[ModelScore],
    versions: Mapping[str, str],
    *,
    escalate: bool = True,
    reference: str = REFERENCE_MODEL,
    rubric: Rubric = RUBRIC,
) -> Run:
    """Evaluate each model's backtest, store the results, and queue failing models.

    ``versions`` maps each model's name to its version. The reference model
    (persistence) is what skill is measured against, so it has no skill
    score of its own. It's evaluated and reported like the others, but
    never queued: it isn't served, and a reviewer can't change it.
    """

    results = [
        evaluate_forecast(
            score,
            version=versions.get(score.model, "unknown"),
            reference=score.model == reference,
            rubric=rubric,
        )
        for score in scores
    ]
    return _finish(session, results, escalate=escalate, rubric=rubric)


def render_run(run: Run) -> str:
    """A run's results as a Markdown report."""

    lines = [
        f"Run {run.id}: {len(run.results)} output(s), "
        + ", ".join(f"{count} {verdict}" for verdict, count in sorted(run.verdicts.items()))
        + f"; {run.escalated} queued for review",
        "",
    ]
    for result in run.results:
        evaluation = result.evaluation
        score = "n/a" if evaluation.score is None else f"{evaluation.score:.2f}"
        note = (
            " (reference model: reported, never queued)" if result.metrics.get("reference") else ""
        )
        lines.append(f"- `{result.ref}` ({result.version}): {evaluation.verdict}, {score}{note}")
        lines += [f"  - {reason}" for reason in evaluation.reasons]
        lines += [
            f"  - {s.criterion}: {s.note}"
            for s in evaluation.scores
            if s.note and s.score < RUBRIC.criterion(s.criterion).top
        ]
    return "\n".join(lines) + "\n"
