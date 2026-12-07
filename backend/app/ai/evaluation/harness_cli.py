"""The evaluation harness from a terminal (Phase 4 Story 7.2).

    python -m app.ai.evaluation.harness_cli stories
    python -m app.ai.evaluation.harness_cli stories --template qso_story@1 --again
    python -m app.ai.evaluation.harness_cli recorded outputs.jsonl
    python -m app.ai.evaluation.harness_cli forecasts --csv-dir ~/radio-atlas-export
    python -m app.ai.evaluation.harness_cli compare qso_story@1 qso_story@2

None of these call a model. ``stories`` and ``forecasts`` queue anything
that doesn't pass for review; ``--no-escalate`` only reports. ``compare``
exits 1 when the candidate is a regression, so it can gate a template
change. See docs/architecture/Evaluation_Harness.md.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from datetime import UTC, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.ai.evaluation.harness import (
    EvaluationStore,
    compare,
    read_recorded,
    render_comparison,
    render_run,
    run_forecasts,
    run_recorded,
    run_stories,
)
from app.forecast import backtest
from app.forecast.models import BandTarget
from app.forecast.service import default_models
from app.infrastructure.database.session import create_session


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    stories = commands.add_parser("stories", help="evaluate stored QSO Stories")
    stories.add_argument("--template", action="append", help="only this template version")
    stories.add_argument("--again", action="store_true", help="include stories already evaluated")
    stories.add_argument("--no-escalate", dest="escalate", action="store_false")

    recorded = commands.add_parser("recorded", help="evaluate recorded model outputs (JSON Lines)")
    recorded.add_argument("path", type=Path)

    forecasts = commands.add_parser("forecasts", help="backtest forecast models and evaluate them")
    forecasts.add_argument("--csv-dir", type=Path, required=True)
    forecasts.add_argument("--bands", default="20m,17m,15m,12m,10m")
    forecasts.add_argument("--mode", default="FT8")
    forecasts.add_argument("--days", type=int, default=14)
    forecasts.add_argument("--every-hours", type=int, default=6)
    forecasts.add_argument("--horizon", type=int, default=24)
    forecasts.add_argument("--no-escalate", dest="escalate", action="store_false")

    versus = commands.add_parser("compare", help="compare two versions' stored results")
    versus.add_argument("baseline")
    versus.add_argument("candidate")
    versus.add_argument("--kind", choices=("qso_story", "forecast"), default="qso_story")
    return parser


def run(session: Session, args: argparse.Namespace) -> tuple[str, int]:
    """The report to print and the exit code."""

    if args.command == "stories":
        return render_run(
            run_stories(session, templates=args.template, again=args.again, escalate=args.escalate)
        ), 0
    if args.command == "recorded":
        return render_run(run_recorded(session, read_recorded(args.path))), 0
    if args.command == "forecasts":
        archive = backtest.Archive.from_csv(args.csv_dir.expanduser())
        end = max(archive.collected) - args.horizon * backtest.HOUR
        start = end - timedelta(days=args.days)
        result = asyncio.run(
            backtest.run_backtest(
                archive,
                [BandTarget(band=band, mode=args.mode) for band in args.bands.split(",")],
                backtest.issue_times(
                    start.astimezone(UTC), end.astimezone(UTC), timedelta(hours=args.every_hours)
                ),
                horizon_hours=args.horizon,
            )
        )
        versions = {name: model.version for name, model in default_models().items()}
        scores = backtest.score(result)
        return render_run(run_forecasts(session, scores, versions, escalate=args.escalate)), 0
    comparison = compare(
        EvaluationStore(session).results(args.kind, versions=[args.baseline, args.candidate]),
        args.baseline,
        args.candidate,
    )
    return render_comparison(comparison), 1 if comparison.regressed else 0


def main(argv: Sequence[str] | None = None, session: Any = None) -> int:
    args = build_parser().parse_args(argv)
    own = session is None
    session = session or create_session()
    try:
        output, code = run(session, args)
        session.commit() if own else session.flush()
    except ValueError as error:
        session.rollback() if own else None
        print(f"error: {error}", file=sys.stderr)
        return 2
    finally:
        if own:
            session.close()
    print(output, end="")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
