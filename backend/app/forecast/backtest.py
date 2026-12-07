"""Backtesting forecast models against what happened (Phase 4 Story 5.4).

Forecasts are replayed at past moments through ``ForecastService``, with
history loaded as it was then, and each forecast hour is scored against
the rollups for that hour:

- **Brier score**: the mean squared error of the opening probability
  (0 is perfect; always saying 50% scores 0.25).
- **Skill against persistence**: ``1 - Brier / Brier(persistence)`` over
  the same hours. Above 0, the model beats "same hour yesterday".
- **Reliability**: hours grouped by forecast probability, comparing it
  with how often they opened. A calibrated model's 70% opens 70% of the time.
- **Range coverage**: how often the activity range contained the actual
  reports, against the coverage it stated.
- **By confidence level**: Brier and coverage for high, medium and low,
  which should get worse in that order.

Hours that weren't collected aren't scored: their outcome is unknown.
Each outcome is judged by the threshold the forecast stated, so a model is
scored on the question it answered.

Run on exported rollups (backend/docs/architecture/Forecast_Engine.md):

    python -m app.forecast.backtest --csv-dir ~/radio-atlas-export
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.forecast.base import ForecastModel, ForecastUnavailableError
from app.forecast.inputs import ForecastInputs, SolarReading
from app.forecast.models import BandTarget, StationTarget, floor_hour
from app.forecast.outcomes import HourlyActivity, is_open
from app.forecast.service import ForecastService, default_models

HOUR = timedelta(hours=1)
# Forecasts are issued 20 minutes past the hour, after that hour's rollup.
ISSUE_OFFSET = timedelta(minutes=20)
BINS = 10


class Archive:
    """Band rollups and solar readings held in memory, served as they were at any time."""

    def __init__(
        self,
        activity: Mapping[tuple[str, str], Sequence[HourlyActivity]],
        solar: Sequence[SolarReading] = (),
        collected: Iterable[datetime] | None = None,
    ) -> None:
        self._activity = {
            key: sorted(rows, key=lambda r: r.start) for key, rows in activity.items()
        }
        self._by_hour = {
            key: {row.start: row for row in rows} for key, rows in self._activity.items()
        }
        self._solar = sorted(solar, key=lambda r: r.observed_at)
        # Collected: hours in which any band had a rollup (as the loader decides).
        self.collected = frozenset(
            collected
            if collected is not None
            else (row.start for rows in self._activity.values() for row in rows)
        )

    @property
    def bands(self) -> list[tuple[str, str]]:
        return sorted(self._activity)

    def at(self, target: BandTarget, hour: datetime) -> HourlyActivity | None:
        return self._by_hour.get((target.band, target.mode), {}).get(hour)

    def load(
        self, target: BandTarget | StationTarget, start: datetime, through: datetime
    ) -> ForecastInputs:
        if not isinstance(target, BandTarget):
            raise ValueError("the archive holds band rollups only")
        rows = self._activity.get((target.band, target.mode), [])
        return ForecastInputs(
            target=target,
            history_start=start,
            data_through=through,
            activity=[row for row in rows if start <= row.start < through],
            solar=[r for r in self._solar if start <= r.observed_at < through],
            collected=frozenset(hour for hour in self.collected if start <= hour < through),
        )

    @classmethod
    def from_csv(cls, directory: Path) -> Archive:
        """Files written by the export script: band_hourly.csv and solar.csv."""

        activity: dict[tuple[str, str], list[HourlyActivity]] = defaultdict(list)
        with (directory / "band_hourly.csv").open() as file:
            for row in csv.DictReader(file):
                activity[(row["band"], row["mode"])].append(
                    HourlyActivity(
                        _timestamp(row["bucket_start"]),
                        int(row["observation_count"]),
                        int(row["unique_sender_count"]),
                    )
                )
        solar = []
        solar_path = directory / "solar.csv"
        if solar_path.exists():
            with solar_path.open() as file:
                solar = [
                    SolarReading(
                        _timestamp(row["observed_at"]), row["observation_type"], float(row["value"])
                    )
                    for row in csv.DictReader(file)
                ]
        return cls(activity, solar)


def _timestamp(value: str) -> datetime:
    """Postgres CSV times: ``2026-11-06 06:00:00+00``."""

    if value.endswith(("+00", "-00")):
        value += ":00"
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@dataclass(frozen=True)
class ScoredHour:
    model: str
    target: str
    issued_at: datetime
    start: datetime
    lead_hours: int
    probability: float
    opened: bool
    level: str
    reports: int
    lower: float | None
    upper: float | None
    stated_coverage: float | None

    @property
    def squared_error(self) -> float:
        return (self.probability - self.opened) ** 2

    @property
    def in_range(self) -> bool | None:
        if self.lower is None or self.upper is None:
            return None
        return self.lower <= self.reports <= self.upper


@dataclass
class Backtest:
    scored: list[ScoredHour] = field(default_factory=list)
    forecasts: Counter[str] = field(default_factory=Counter)
    # (model, reason) for forecasts that couldn't be made.
    unavailable: Counter[tuple[str, str]] = field(default_factory=Counter)


async def run_backtest(
    archive: Archive,
    targets: Sequence[BandTarget],
    issue_times: Sequence[datetime],
    *,
    horizon_hours: int = 24,
    models: Mapping[str, ForecastModel] | None = None,
) -> Backtest:
    """Every model's forecasts for every target at every issue time, scored."""

    models = dict(models or default_models())
    service = ForecastService(models, default=next(iter(models)), load=archive.load)
    result = Backtest()
    for target in targets:
        for as_of in issue_times:
            for name in models:
                try:
                    forecast = await service.forecast(
                        target, horizon_hours=horizon_hours, as_of=as_of, model=name
                    )
                except ForecastUnavailableError as error:
                    result.unavailable[(name, error.reason)] += 1
                    continue
                result.forecasts[name] += 1
                for hour in forecast.hours:
                    if hour.start not in archive.collected:
                        continue  # The outcome is unknown.
                    actual = archive.at(target, hour.start)
                    result.scored.append(
                        ScoredHour(
                            model=name,
                            target=target.label(),
                            issued_at=as_of,
                            start=hour.start,
                            lead_hours=int((hour.start - forecast.data_through) / HOUR),
                            probability=hour.opening_probability,
                            opened=is_open(target, actual, forecast.opening_threshold),
                            level=hour.confidence.level,
                            reports=actual.reports if actual else 0,
                            lower=hour.activity.lower if hour.activity else None,
                            upper=hour.activity.upper if hour.activity else None,
                            stated_coverage=hour.activity.coverage if hour.activity else None,
                        )
                    )
    return result


# Scoring


@dataclass(frozen=True)
class Reliability:
    low: float
    high: float
    hours: int
    mean_probability: float
    opened: float


@dataclass(frozen=True)
class ModelScore:
    model: str
    forecasts: int
    hours: int
    brier: float
    # Against persistence on the hours both scored; None without persistence.
    skill: float | None
    base_rate: float
    reliability: tuple[Reliability, ...]
    range_hours: int
    range_coverage: float | None
    stated_coverage: float | None
    by_level: dict[str, dict[str, float | int | None]]
    unavailable: dict[str, int]


def _range_stats(hours: Sequence[ScoredHour]) -> tuple[int, float | None, float | None]:
    ranged = [h for h in hours if h.in_range is not None]
    if not ranged:
        return 0, None, None
    covered = sum(bool(h.in_range) for h in ranged) / len(ranged)
    stated = statistics.fmean(h.stated_coverage for h in ranged if h.stated_coverage is not None)
    return len(ranged), covered, stated


def score(result: Backtest, reference: str = "persistence") -> list[ModelScore]:
    by_model: dict[str, list[ScoredHour]] = defaultdict(list)
    for hour in result.scored:
        by_model[hour.model].append(hour)
    keyed = {
        model: {(h.target, h.issued_at, h.start): h for h in hours}
        for model, hours in by_model.items()
    }
    scores = []
    for model in sorted(set(by_model) | {m for m, _ in result.unavailable}):
        hours = by_model.get(model, [])
        skill = None
        if model != reference and reference in keyed and hours:
            shared = [k for k in keyed[model] if k in keyed[reference]]
            if shared:
                own = statistics.fmean(keyed[model][k].squared_error for k in shared)
                ref = statistics.fmean(keyed[reference][k].squared_error for k in shared)
                skill = 1 - own / ref if ref else None
        bins = []
        for n in range(BINS):
            low, high = n / BINS, (n + 1) / BINS
            inside = [
                h
                for h in hours
                if low <= h.probability < high or (n == BINS - 1 and h.probability == 1)
            ]
            if inside:
                bins.append(
                    Reliability(
                        low,
                        high,
                        len(inside),
                        statistics.fmean(h.probability for h in inside),
                        statistics.fmean(h.opened for h in inside),
                    )
                )
        by_level: dict[str, dict[str, float | int | None]] = {}
        for level in ("high", "medium", "low"):
            at_level = [h for h in hours if h.level == level]
            if at_level:
                count, covered, stated = _range_stats(at_level)
                by_level[level] = {
                    "hours": len(at_level),
                    "brier": statistics.fmean(h.squared_error for h in at_level),
                    "range_coverage": covered,
                    "stated_coverage": stated,
                }
        range_hours, covered, stated = _range_stats(hours)
        scores.append(
            ModelScore(
                model=model,
                forecasts=result.forecasts[model],
                hours=len(hours),
                brier=statistics.fmean(h.squared_error for h in hours) if hours else float("nan"),
                skill=skill,
                base_rate=statistics.fmean(h.opened for h in hours) if hours else float("nan"),
                reliability=tuple(bins),
                range_hours=range_hours,
                range_coverage=covered,
                stated_coverage=stated,
                by_level=by_level,
                unavailable={
                    reason: count for (m, reason), count in result.unavailable.items() if m == model
                },
            )
        )
    return scores


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def _num(value: float | None, digits: int = 3) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def render(scores: Sequence[ModelScore], *, title: str) -> str:
    """The scores as a Markdown report."""

    lines = [
        f"# {title}",
        "",
        "| Model | Forecasts | Hours scored | Opened | Brier | Skill vs persistence "
        "| Range coverage (stated) |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for s in scores:
        lines.append(
            f"| {s.model} | {s.forecasts} | {s.hours} | {_pct(s.base_rate)} | {_num(s.brier)} "
            f"| {_num(s.skill, 2)} | {_pct(s.range_coverage)} ({_pct(s.stated_coverage)}) |"
        )
    for s in scores:
        lines += ["", f"## {s.model}", ""]
        if s.unavailable:
            lines.append(
                "Not forecast: "
                + ", ".join(
                    f"{reason} ({count})" for reason, count in sorted(s.unavailable.items())
                )
                + "."
            )
            lines.append("")
        if s.reliability:
            lines += [
                "| Forecast probability | Hours | Mean forecast | Opened |",
                "| --- | --- | --- | --- |",
            ]
            lines += [
                f"| {b.low:.0%}–{b.high:.0%} | {b.hours} | {b.mean_probability:.0%} "
                f"| {b.opened:.0%} |"
                for b in s.reliability
            ]
            lines.append("")
        if s.by_level:
            lines += [
                "| Confidence | Hours | Brier | Range coverage (stated) |",
                "| --- | --- | --- | --- |",
            ]
            lines += [
                f"| {level} | {v['hours']} | {_num(v['brier'])} "
                f"| {_pct(v['range_coverage'])} ({_pct(v['stated_coverage'])}) |"
                for level, v in s.by_level.items()
            ]
    return "\n".join(lines) + "\n"


def issue_times(start: datetime, end: datetime, every: timedelta) -> list[datetime]:
    times = []
    at = floor_hour(start)
    while at <= end:
        times.append(at + ISSUE_OFFSET)
        at += every
    return times


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--csv-dir", type=Path, required=True)
    parser.add_argument("--bands", default="20m,17m,15m,12m,10m")
    parser.add_argument("--mode", default="FT8")
    parser.add_argument("--start", type=datetime.fromisoformat, help="first issue time (UTC)")
    parser.add_argument("--end", type=datetime.fromisoformat, help="last issue time (UTC)")
    parser.add_argument("--every-hours", type=int, default=6)
    parser.add_argument("--horizon", type=int, default=24)
    parser.add_argument("--json", type=Path, help="also write the scores as JSON")
    args = parser.parse_args(argv)

    archive = Archive.from_csv(args.csv_dir.expanduser())
    last = max(archive.collected)
    end = (args.end or last - args.horizon * HOUR).replace(tzinfo=UTC)
    start = (args.start or end - timedelta(days=14)).replace(tzinfo=UTC)
    targets = [BandTarget(band=band, mode=args.mode) for band in args.bands.split(",")]
    result = asyncio.run(
        run_backtest(
            archive,
            targets,
            issue_times(start, end, timedelta(hours=args.every_hours)),
            horizon_hours=args.horizon,
        )
    )
    scores = score(result)
    title = (
        f"Forecast backtest: {args.bands} {args.mode}, issued every {args.every_hours} h "
        f"from {start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M} UTC, {args.horizon} h ahead"
    )
    print(render(scores, title=title))
    if args.json:
        args.json.write_text(json.dumps([asdict(s) for s in scores], indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
