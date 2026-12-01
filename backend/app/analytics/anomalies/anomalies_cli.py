"""Score a historical window: calibration report, optional backfill.

Baselines are recomputed as of each bucket's UTC day, so results are
reproducible and never use future data. Dry run by default (read-only):

    python -m app.analytics.anomalies.anomalies_cli --start 2026-11-01 --end 2026-11-20

Store the events (backfill), replacing any earlier ones in the window:

    python -m app.analytics.anomalies.anomalies_cli --start 2026-11-01 --end 2026-11-20 --write

Check against known events (Story 5.5): recall, and radio events outside any
known event per day. ``--kp-events`` adds Kp >= 5 windows as all-band events:

    python -m app.analytics.anomalies.anomalies_cli --start ... --end ... \
        --events-csv known_events.csv --kp-events
"""

import argparse
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from app.analytics.aggregation.jobs import floor_to_day
from app.analytics.anomalies.config import DEFAULT_SCORING_CONFIG
from app.analytics.anomalies.detection import DetectionResult, refresh_anomalies, score_window
from app.analytics.anomalies.evaluation.models import KnownEvent
from app.analytics.anomalies.evaluation.pipeline import DetectionSummary, summarize
from app.analytics.anomalies.evaluation.sources import (
    KP_STORM_THRESHOLD,
    kp_storm_events,
    load_events_csv,
)
from app.analytics.anomalies.models import AnomalyCandidate, Resolution
from app.analytics.anomalies.queries import load_kp_readings
from app.analytics.anomalies.robust import median_of
from app.analytics.anomalies.scoring import meets_persist_threshold
from app.infrastructure.database.session import create_session


def _parse_day(value: str) -> datetime:
    return floor_to_day(datetime.fromisoformat(value).replace(tzinfo=UTC))


def format_report(result: DetectionResult, *, persisted_only: bool) -> str:
    candidates = [
        c
        for c in result.candidates
        if not persisted_only or meets_persist_threshold(c, DEFAULT_SCORING_CONFIG)
    ]
    days = max((result.end - result.start).days, 1)
    lines = [
        f"Window {result.start.date()} to {result.end.date()} ({result.resolution}); "
        f"{result.scored_buckets} buckets scored; {len(candidates)} events "
        f"({len(candidates) / days:.1f}/day)",
        "",
        "| Type | Severity | Events | Median score |",
        "| --- | --- | ---: | ---: |",
    ]
    groups: dict[tuple[str, str], list[AnomalyCandidate]] = {}
    for candidate in candidates:
        key = (candidate.anomaly_type.value, candidate.severity.value)
        groups.setdefault(key, []).append(candidate)
    for (kind, severity), group in sorted(groups.items()):
        median = median_of([c.score for c in group])
        lines.append(f"| {kind} | {severity} | {len(group)} | {median:.3f} |")

    by_dimension = Counter(c.dimension.serialize() for c in candidates)
    if by_dimension:
        lines += ["", "Most flagged dimensions:"]
        lines += [f"- {key}: {count}" for key, count in by_dimension.most_common(10)]
    if result.missing_baselines:
        lines += ["", "Warning: some buckets had no baselines and were not scored."]
    return "\n".join(lines)


def format_known_events(summary: DetectionSummary) -> str:
    recall = summary.recall
    lines = [
        "",
        f"Known events: {len(summary.matches)}; recall "
        + ("n/a" if recall is None else f"{recall:.0%}")
        + f"; radio events outside known events: {len(summary.false_positives)} "
        f"({summary.false_positives_per_day:.2f}/day over {summary.scored_days} days)",
        "",
        "| Event | Start | End | Band | Detected | Max severity |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for match in summary.matches:
        event = match.event
        worst = max((c.severity for c in match.candidates), key=lambda s: s.rank, default=None)
        lines.append(
            f"| {event.label} | {event.start.isoformat()} | {event.end.isoformat()} "
            f"| {event.band or 'all'} | {'yes' if match.detected else 'no'} "
            f"| {worst.value if worst else '-'} |"
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--start", type=_parse_day, required=True, help="UTC day, inclusive")
    parser.add_argument("--end", type=_parse_day, required=True, help="UTC day, exclusive")
    parser.add_argument("--resolution", choices=("hour", "day"), default="hour")
    parser.add_argument("--write", action="store_true", help="store events (backfill)")
    parser.add_argument(
        "--all-candidates",
        action="store_true",
        help="report every candidate, not only those meeting the storage threshold",
    )
    parser.add_argument(
        "--events-csv",
        type=Path,
        help="known events to check against (columns: start, end, label, optional band)",
    )
    parser.add_argument(
        "--kp-events",
        action="store_true",
        help=f"add Kp >= {KP_STORM_THRESHOLD:g} windows from solar_conditions as known events",
    )
    args = parser.parse_args(argv)
    if args.end <= args.start:
        parser.error("--end must be after --start")

    resolution: Resolution = args.resolution
    with create_session() as session:
        if args.write:
            result = refresh_anomalies(
                session,
                resolution=resolution,
                start=args.start,
                end=args.end,
                baseline_source="computed",
            )
            session.commit()
        else:
            result = score_window(
                session,
                resolution=resolution,
                start=args.start,
                end=args.end,
                baseline_source="computed",
            )
        events: list[KnownEvent] = []
        if args.events_csv is not None:
            events.extend(load_events_csv(args.events_csv))
        if args.kp_events:
            readings = load_kp_readings(session, start=args.start, end=args.end)
            events.extend(
                kp_storm_events(at for at, value in readings if value >= KP_STORM_THRESHOLD)
            )

    print(f"Detector {DEFAULT_SCORING_CONFIG.version}" + (" (stored)" if args.write else ""))
    print(format_report(result, persisted_only=not args.all_candidates))
    if args.events_csv is not None or args.kp_events:
        summary = summarize(
            result.candidates,
            events,
            scored_buckets=result.radio_buckets,
            persisted_only=not args.all_candidates,
        )
        print(format_known_events(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
