"""Human review of AI outputs (Phase 4 Story 7.3). See docs/architecture/Review_Workflow.md.

Outputs reach the queue three ways: an automatic evaluation that didn't
pass (escalation), visitors flagging a QSO Story, or a sample chosen for
review. Reviewers score the rubric's human criteria, comment, and resolve
each item by keeping the output or withdrawing it. A withdrawn story is
never served again.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, get_args

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.ai.evaluation.rubric import (
    RUBRIC,
    CriterionScore,
    Evaluation,
    OutputKind,
    Rubric,
    evaluate,
)
from app.infrastructure.database.models import (
    QSOStoryRecord,
    ReviewAnnotationRecord,
    ReviewFlagRecord,
    ReviewItemRecord,
)

Reason = Literal["critical_failure", "low_score", "visitor_flag", "sample", "manual"]
FlagCategory = Literal["wrong", "unclear", "not_useful", "offensive", "other"]
Outcome = Literal["kept", "withdrawn"]
FLAG_CATEGORIES: tuple[str, ...] = get_args(FlagCategory)

# Lower is more urgent.
PRIORITY: dict[Reason, int] = {
    "critical_failure": 0,
    "low_score": 1,
    "visitor_flag": 2,
    "manual": 2,
    "sample": 3,
}
# This many visitors calling a story wrong or offensive is as urgent as a
# critical failure.
URGENT_FLAGS = 3


class ReviewError(Exception):
    pass


@dataclass(frozen=True)
class ReviewItem:
    id: uuid.UUID
    output_kind: OutputKind
    output_ref: str
    status: str
    priority: int
    reasons: tuple[str, ...]
    verdict: str | None
    score: float | None
    outcome: str | None
    created_at: datetime
    flags: int = 0

    @classmethod
    def of(cls, record: ReviewItemRecord, flags: int = 0) -> ReviewItem:
        return cls(
            id=record.id,
            output_kind=record.output_kind,  # type: ignore[arg-type]
            output_ref=record.output_ref,
            status=record.status,
            priority=record.priority,
            reasons=tuple(record.reasons),
            verdict=record.verdict,
            score=record.score,
            outcome=record.outcome,
            created_at=record.created_at,
            flags=flags,
        )


@dataclass(frozen=True)
class Annotation:
    reviewer: str
    kind: str
    scores: tuple[CriterionScore, ...]
    comment: str | None
    created_at: datetime


@dataclass(frozen=True)
class Flag:
    category: str
    comment: str | None
    created_at: datetime


@dataclass(frozen=True)
class ReviewDetail:
    item: ReviewItem
    annotations: tuple[Annotation, ...]
    flags: tuple[Flag, ...]
    evaluation: Evaluation


class ReviewQueue:
    """The queue on one session. Callers commit."""

    def __init__(self, session: Session, *, rubric: Rubric = RUBRIC) -> None:
        self.session = session
        self.rubric = rubric

    # Getting into the queue

    def enqueue(self, output_kind: OutputKind, output_ref: str, reason: Reason) -> ReviewItemRecord:
        """The open item for an output, created if needed, with ``reason`` added."""

        record = self._open(output_kind, output_ref)
        if record is None:
            record = ReviewItemRecord(
                id=uuid.uuid4(),
                output_kind=output_kind,
                output_ref=output_ref,
                status="open",
                priority=PRIORITY[reason],
                reasons=[reason],
                rubric=self.rubric.version,
                created_at=datetime.now(UTC),
            )
            self.session.add(record)
        elif reason not in record.reasons:
            record.reasons = [*record.reasons, reason]
        record.priority = min(record.priority, PRIORITY[reason])
        self.session.flush()
        return record

    def escalate(self, output_ref: str, evaluation: Evaluation) -> ReviewItemRecord | None:
        """Queue an output whose automatic evaluation didn't pass.

        ``fail`` with a critical criterion at 0 goes to the top of the queue;
        any other ``fail`` or ``review`` next. Passing and incomplete
        evaluations aren't queued. The automatic scores are kept with the
        item so the reviewer sees them.
        """

        if evaluation.verdict not in ("fail", "review"):
            return None
        critical = any(reason.startswith("Critical: ") for reason in evaluation.reasons)
        reason: Reason = "critical_failure" if critical else "low_score"
        record = self.enqueue(evaluation.output, output_ref, reason)
        self._annotate(
            record,
            "code",
            "escalation",
            evaluation.scores,
            "; ".join(evaluation.reasons) or None,
        )
        self._rescore(record)
        return record

    def flag(
        self,
        story_id: uuid.UUID,
        *,
        visitor: str,
        category: FlagCategory,
        comment: str | None = None,
    ) -> ReviewItemRecord:
        """A visitor's flag on a stored story. One per visitor per story."""

        exists = self.session.scalar(
            select(QSOStoryRecord.id).where(
                QSOStoryRecord.id == story_id, QSOStoryRecord.withdrawn_at.is_(None)
            )
        )
        if exists is None:
            raise ReviewError(f"No QSO Story {story_id}")
        record = self.enqueue("qso_story", str(story_id), "visitor_flag")
        self.session.execute(
            insert(ReviewFlagRecord)
            .values(
                id=uuid.uuid4(),
                item_id=record.id,
                visitor=visitor,
                category=category,
                comment=comment,
            )
            .on_conflict_do_nothing(constraint="uq_review_flags_visitor")
        )
        serious = self.session.scalar(
            select(func.count())
            .select_from(ReviewFlagRecord)
            .where(
                ReviewFlagRecord.item_id == record.id,
                ReviewFlagRecord.category.in_(("wrong", "offensive")),
            )
        )
        if (serious or 0) >= URGENT_FLAGS or category == "offensive":
            record.priority = 0
        self.session.flush()
        return record

    # Reviewing

    def open_items(self, *, limit: int = 50) -> list[ReviewItem]:
        """Open items, most urgent first, then oldest first."""

        flags = (
            select(ReviewFlagRecord.item_id, func.count().label("flags"))
            .group_by(ReviewFlagRecord.item_id)
            .subquery()
        )
        rows = self.session.execute(
            select(ReviewItemRecord, func.coalesce(flags.c.flags, 0))
            .outerjoin(flags, flags.c.item_id == ReviewItemRecord.id)
            .where(ReviewItemRecord.status == "open")
            .order_by(
                ReviewItemRecord.priority,
                func.coalesce(flags.c.flags, 0).desc(),
                ReviewItemRecord.created_at,
            )
            .limit(limit)
        ).all()
        return [ReviewItem.of(record, count) for record, count in rows]

    def detail(self, item_id: uuid.UUID) -> ReviewDetail:
        record = self._get(item_id)
        annotations = self.session.scalars(
            select(ReviewAnnotationRecord)
            .where(ReviewAnnotationRecord.item_id == item_id)
            .order_by(ReviewAnnotationRecord.created_at, ReviewAnnotationRecord.id)
        ).all()
        flags = self.session.scalars(
            select(ReviewFlagRecord)
            .where(ReviewFlagRecord.item_id == item_id)
            .order_by(ReviewFlagRecord.created_at)
        ).all()
        return ReviewDetail(
            item=ReviewItem.of(record, len(flags)),
            annotations=tuple(
                Annotation(
                    reviewer=a.reviewer,
                    kind=a.kind,
                    scores=tuple(CriterionScore.model_validate(s) for s in a.scores or []),
                    comment=a.comment,
                    created_at=a.created_at,
                )
                for a in annotations
            ),
            flags=tuple(Flag(f.category, f.comment, f.created_at) for f in flags),
            evaluation=self._evaluation(record),
        )

    def score(
        self,
        item_id: uuid.UUID,
        *,
        reviewer: str,
        scores: Iterable[CriterionScore] = (),
        comment: str | None = None,
    ) -> Evaluation:
        """Record a reviewer's scores and comment; the item's verdict is updated.

        Scores are checked against the rubric before anything is stored. A
        reviewer's score for a criterion replaces earlier ones.
        """

        record = self._get(item_id)
        if record.status != "open":
            raise ReviewError("This item is resolved")
        given = tuple(s.model_copy(update={"scorer": reviewer}) for s in scores)
        if not given and not comment:
            raise ReviewError("Give at least one score or a comment")
        # Validates the new scores before storing them.
        evaluate(record.output_kind, [*self._scores(record), *given], rubric=self.rubric)  # type: ignore[arg-type]
        self._annotate(record, reviewer, "scores" if given else "comment", given, comment)
        evaluation = self._rescore(record)
        if any(r.startswith("Critical: ") for r in evaluation.reasons):
            record.priority = 0
        self.session.flush()
        return evaluation

    def resolve(
        self,
        item_id: uuid.UUID,
        *,
        reviewer: str,
        outcome: Outcome,
        note: str | None = None,
    ) -> ReviewItem:
        """Close an item. ``withdrawn`` takes a QSO Story out of service."""

        record = self._get(item_id)
        if record.status != "open":
            raise ReviewError("This item is already resolved")
        now = datetime.now(UTC)
        if outcome == "withdrawn":
            if record.output_kind != "qso_story":
                raise ReviewError("Only QSO Stories can be withdrawn; forecasts are models")
            story = self.session.get(QSOStoryRecord, uuid.UUID(record.output_ref))
            if story is not None and story.withdrawn_at is None:
                story.withdrawn_at = now
        record.status = "resolved"
        record.outcome = outcome
        record.resolved_by = reviewer
        record.resolved_at = now
        self._annotate(record, reviewer, "resolution", (), note or outcome)
        self.session.flush()
        return ReviewItem.of(record)

    # Internals

    def _open(self, output_kind: str, output_ref: str) -> ReviewItemRecord | None:
        return self.session.scalar(
            select(ReviewItemRecord).where(
                ReviewItemRecord.output_kind == output_kind,
                ReviewItemRecord.output_ref == output_ref,
                ReviewItemRecord.status == "open",
            )
        )

    def _get(self, item_id: uuid.UUID) -> ReviewItemRecord:
        record = self.session.get(ReviewItemRecord, item_id)
        if record is None:
            raise ReviewError(f"No review item {item_id}")
        return record

    def _annotate(
        self,
        record: ReviewItemRecord,
        reviewer: str,
        kind: str,
        scores: Sequence[CriterionScore],
        comment: str | None,
    ) -> None:
        self.session.add(
            ReviewAnnotationRecord(
                id=uuid.uuid4(),
                item_id=record.id,
                reviewer=reviewer,
                kind=kind,
                scores=[s.model_dump() for s in scores] or None,
                comment=comment,
                created_at=datetime.now(UTC),
            )
        )
        self.session.flush()

    def _scores(self, record: ReviewItemRecord) -> list[CriterionScore]:
        rows = self.session.scalars(
            select(ReviewAnnotationRecord.scores)
            .where(
                ReviewAnnotationRecord.item_id == record.id,
                ReviewAnnotationRecord.scores.is_not(None),
            )
            .order_by(ReviewAnnotationRecord.created_at, ReviewAnnotationRecord.id)
        ).all()
        return [CriterionScore.model_validate(s) for scores in rows for s in scores or []]

    def _evaluation(self, record: ReviewItemRecord) -> Evaluation:
        return evaluate(record.output_kind, self._scores(record), rubric=self.rubric)  # type: ignore[arg-type]

    def _rescore(self, record: ReviewItemRecord) -> Evaluation:
        evaluation = self._evaluation(record)
        record.verdict = evaluation.verdict
        record.score = evaluation.score
        return evaluation
