"""The review queue from a terminal (Phase 4 Story 7.3).

    python -m app.ai.evaluation.review_cli list
    python -m app.ai.evaluation.review_cli show 3f2a
    python -m app.ai.evaluation.review_cli score 3f2a --reviewer kelly \\
        --set story.claims_supported=2 --set story.plain_language=1 --comment "..."
    python -m app.ai.evaluation.review_cli resolve 3f2a --reviewer kelly --outcome kept
    python -m app.ai.evaluation.review_cli sample --stories 5

Items can be named by any unique prefix of their id. There is no web
interface: reviewing needs database access, which keeps it to the owner.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from collections.abc import Sequence
from typing import Any, cast

from sqlalchemy import String, func, select
from sqlalchemy import cast as sql_cast
from sqlalchemy.orm import Session

from app.ai.evaluation.review import (
    Outcome,
    ReviewDetail,
    ReviewError,
    ReviewItem,
    ReviewQueue,
)
from app.ai.evaluation.rubric import RUBRIC, CriterionScore
from app.infrastructure.database.models import QSOStoryRecord, ReviewItemRecord
from app.infrastructure.database.session import create_session


def find(session: Session, prefix: str) -> uuid.UUID:
    """The item whose id starts with ``prefix``."""

    ids = session.scalars(
        select(ReviewItemRecord.id)
        .where(sql_cast(ReviewItemRecord.id, String).startswith(prefix.lower()))
        .limit(2)
    ).all()
    if not ids:
        raise ReviewError(f"No review item starts with {prefix}")
    if len(ids) > 1:
        raise ReviewError(f"More than one item starts with {prefix}; give more of the id")
    return ids[0]


def parse_scores(values: Sequence[str]) -> list[CriterionScore]:
    scores = []
    for value in values:
        criterion, _, score = value.partition("=")
        if not score.isdigit():
            raise ReviewError(f"--set takes criterion=score, e.g. story.plain_language=2: {value}")
        scores.append(CriterionScore(criterion=criterion, score=int(score), scorer="reviewer"))
    return scores


def line(item: ReviewItem) -> str:
    verdict = item.verdict or "unscored"
    flags = f", {item.flags} flag(s)" if item.flags else ""
    return (
        f"{str(item.id)[:8]}  P{item.priority}  {item.output_kind:9}  {verdict:10}  "
        f"{', '.join(item.reasons)}{flags}  {item.output_ref}"
    )


def story_text(session: Session, ref: str) -> list[str]:
    story = session.get(QSOStoryRecord, uuid.UUID(ref))
    if story is None:
        return ["(story not found)"]
    body = story.story
    lines = [f"Headline: {body.get('headline')}"]
    for section in body.get("sections", []):
        lines.append(f"{section.get('kind')}: {section.get('text')}")
    lines.append(f"Limitations: {body.get('limitations')}")
    lines.append(f"Confidence: {body.get('confidence')}; model {story.model}, {story.template}")
    if story.withdrawn_at:
        lines.append(f"Withdrawn {story.withdrawn_at:%Y-%m-%d %H:%M} UTC")
    return lines


def show(session: Session, detail: ReviewDetail) -> list[str]:
    item = detail.item
    lines = [line(item), ""]
    if item.output_kind == "qso_story":
        lines += story_text(session, item.output_ref) + [""]
    scored = {s.criterion: s for s in detail.evaluation.scores}
    lines.append(f"Rubric {RUBRIC.version}:")
    for criterion in RUBRIC.for_output(item.output_kind):
        given = scored.get(criterion.id)
        mark = f"{given.score}/{criterion.top} by {given.scorer}" if given else "-"
        lines.append(f"  {criterion.id:28} {criterion.method:11} {mark:16} {criterion.question}")
    evaluation = detail.evaluation
    lines.append(
        f"Verdict: {evaluation.verdict}"
        + (f" ({evaluation.score:.2f})" if evaluation.score is not None else "")
    )
    lines += [f"  {reason}" for reason in evaluation.reasons]
    if detail.flags:
        lines.append("Flags:")
        lines += [f"  {f.category}: {f.comment or ''}" for f in detail.flags]
    if detail.annotations:
        lines.append("History:")
        lines += [
            f"  {a.created_at:%Y-%m-%d %H:%M} {a.reviewer} {a.kind}: {a.comment or ''}"
            for a in detail.annotations
        ]
    return lines


def sample(session: Session, queue: ReviewQueue, count: int) -> list[str]:
    """Queue recent settled stories that have never been reviewed."""

    reviewed = select(ReviewItemRecord.output_ref).where(
        ReviewItemRecord.output_kind == "qso_story"
    )
    ids = session.scalars(
        select(QSOStoryRecord.id)
        .where(
            QSOStoryRecord.settled,
            QSOStoryRecord.withdrawn_at.is_(None),
            sql_cast(QSOStoryRecord.id, String).not_in(reviewed),
        )
        .order_by(func.random())
        .limit(count)
    ).all()
    return [line(ReviewItem.of(queue.enqueue("qso_story", str(i), "sample"))) for i in ids]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="Open items, most urgent first")
    listing.add_argument("--limit", type=int, default=50)
    shown = commands.add_parser("show", help="An item, its output, scores, flags and history")
    shown.add_argument("item")
    scoring = commands.add_parser("score", help="Score rubric criteria and comment")
    scoring.add_argument("item")
    scoring.add_argument("--reviewer", required=True)
    scoring.add_argument("--set", action="append", default=[], metavar="CRITERION=SCORE")
    scoring.add_argument("--comment")
    resolving = commands.add_parser("resolve", help="Keep or withdraw the output")
    resolving.add_argument("item")
    resolving.add_argument("--reviewer", required=True)
    resolving.add_argument("--outcome", required=True, choices=["kept", "withdrawn"])
    resolving.add_argument("--note")
    sampling = commands.add_parser("sample", help="Queue random unreviewed stories")
    sampling.add_argument("--stories", type=int, default=5)
    return parser


def run(session: Session, args: argparse.Namespace) -> list[str]:
    queue = ReviewQueue(session)
    if args.command == "list":
        items = queue.open_items(limit=args.limit)
        return [line(item) for item in items] or ["The review queue is empty."]
    if args.command == "sample":
        return sample(session, queue, args.stories) or ["No unreviewed stories to sample."]
    item_id = find(session, args.item)
    if args.command == "show":
        return show(session, queue.detail(item_id))
    if args.command == "score":
        evaluation = queue.score(
            item_id,
            reviewer=args.reviewer,
            scores=parse_scores(args.set),
            comment=args.comment,
        )
        return [f"Verdict: {evaluation.verdict}", *evaluation.reasons]
    resolved = queue.resolve(
        item_id, reviewer=args.reviewer, outcome=cast(Outcome, args.outcome), note=args.note
    )
    return [f"Resolved: {resolved.outcome}"]


def main(argv: Sequence[str] | None = None, session: Any = None) -> int:
    args = build_parser().parse_args(argv)
    own = session is None
    session = session or create_session()
    try:
        output = run(session, args)
        session.commit() if own else session.flush()
    except (ReviewError, ValueError) as error:
        session.rollback() if own else None
        print(f"error: {error}", file=sys.stderr)
        return 1
    finally:
        if own:
            session.close()
    print("\n".join(output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
