"""Backtests (Story 5.4) on a synthetic archive whose true probabilities are known.

Each hour a band opens with a known probability that depends on the hour of
day. Open hours have thousands of reports and closed ones a few hundred, as
in production, so ``opening-v2`` (a quarter of the typical daily peak)
recovers the true state. A model that learns the daily pattern should then
be calibrated, beat persistence, and state ranges that hold.
"""

import csv
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.forecast.backtest import (
    Archive,
    ModelScore,
    issue_times,
    main,
    render,
    run_backtest,
    score,
)
from app.forecast.inputs import SolarReading
from app.forecast.models import BandTarget
from app.forecast.outcomes import HourlyActivity

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
START = datetime(2026, 10, 1, tzinfo=UTC)
DAYS = 44
TEN = BandTarget(band="10m", mode="FT8")
TWELVE = BandTarget(band="12m", mode="FT8")


def true_probability(hour: datetime) -> float:
    """Open by day, closed by night, uncertain around dawn and dusk."""

    h = hour.hour
    if 11 <= h < 19:
        return 0.9
    if h in (8, 9, 10, 19, 20):
        return 0.5
    return 0.08


def synthetic(seed: int = 7, *, outage_days: tuple[int, ...] = ()) -> Archive:
    rng = random.Random(seed)
    activity: dict[tuple[str, str], list[HourlyActivity]] = {}
    collected = []
    for band in (TEN, TWELVE):
        rows = []
        for n in range(DAYS * 24):
            hour = START + n * HOUR
            if (hour - START).days in outage_days:
                continue
            opened = rng.random() < true_probability(hour)
            reports = int(rng.uniform(3000, 6000) if opened else rng.uniform(50, 400))
            rows.append(HourlyActivity(hour, reports, max(reports // 20, 1)))
            if band == TEN:
                collected.append(hour)
        activity[(band.band, band.mode)] = rows
    solar = [SolarReading(START + n * 3 * HOUR, "kp_index", 2.0) for n in range(DAYS * 8)]
    return Archive(activity, solar, collected)


async def backtest(archive: Archive, targets: list[BandTarget]) -> dict[str, ModelScore]:
    times = issue_times(START + 30 * DAY, START + (DAYS - 2) * DAY, timedelta(hours=6))
    result = await run_backtest(archive, targets, times, horizon_hours=24)
    return {s.model: s for s in score(result)}


async def test_the_baseline_learns_the_pattern_and_beats_persistence() -> None:
    scores = await backtest(synthetic(), [TEN, TWELVE])
    baseline, persistence = scores["seasonal_baseline"], scores["persistence"]

    # Knowing the true probabilities gives a Brier of about 0.116; estimating
    # them from about 18 effective days costs a little more. Persistence
    # scores about 2p(1 - p), 0.23 here (each hour is scored by four
    # overlapping forecasts, so samples aren't independent).
    assert 0.11 < baseline.brier < 0.145
    assert 0.2 < persistence.brier < 0.3
    assert baseline.skill is not None and baseline.skill > 0.4
    assert baseline.forecasts == persistence.forecasts == 2 * 49
    assert baseline.hours == persistence.hours == 2 * 49 * 24


async def test_the_baseline_is_calibrated() -> None:
    scores = await backtest(synthetic(), [TEN, TWELVE])

    bins = scores["seasonal_baseline"].reliability
    total = sum(b.hours for b in bins)
    # Expected calibration error: how far stated probabilities are from what
    # happened, averaged over all hours. It runs 0.04 to 0.07 across seeds:
    # hours whose recent days were unluckily quiet read low.
    error = sum(b.hours * abs(b.opened - b.mean_probability) for b in bins) / total
    assert error < 0.08


async def test_ranges_contain_outcomes_as_often_as_they_claim() -> None:
    baseline = (await backtest(synthetic(), [TEN, TWELVE]))["seasonal_baseline"]

    assert baseline.range_coverage is not None and baseline.stated_coverage is not None
    assert baseline.range_coverage == pytest.approx(baseline.stated_coverage, abs=0.06)
    assert baseline.range_coverage >= 0.8


async def test_less_history_means_lower_confidence_and_worse_scores() -> None:
    """Outages in the history leave some hours thinly supported: they should
    be rated lower, and be less accurate."""

    archive = synthetic(seed=11, outage_days=tuple(range(8, 29)))
    baseline = (await backtest(archive, [TEN, TWELVE]))["seasonal_baseline"]

    levels = baseline.by_level
    assert set(levels) == {"high", "medium", "low"}
    briers = [levels[level]["brier"] for level in ("high", "medium", "low")]
    assert briers == sorted(briers)  # type: ignore[type-var]


async def test_outage_hours_are_not_scored() -> None:
    archive = synthetic(outage_days=(40,))
    times = issue_times(START + 39 * DAY, START + 39 * DAY, timedelta(hours=6))

    result = await run_backtest(archive, [TEN], times, horizon_hours=24)

    outage = {START + 40 * DAY + n * HOUR for n in range(24)}
    assert result.scored and not any(hour.start in outage for hour in result.scored)


async def test_bands_without_history_are_counted_not_scored() -> None:
    absent = BandTarget(band="160m", mode="CW")
    times = issue_times(START + 35 * DAY, START + 35 * DAY, timedelta(hours=6))

    result = await run_backtest(synthetic(), [absent], times, horizon_hours=6)

    assert result.scored == []
    assert result.unavailable == {
        ("seasonal_baseline", "no_history"): 1,
        ("persistence", "no_history"): 1,
    }
    assert {s.model: s.unavailable for s in score(result)}["persistence"] == {"no_history": 1}


def test_issue_times() -> None:
    times = issue_times(START + timedelta(minutes=50), START + 12 * HOUR, timedelta(hours=6))

    assert times == [START + timedelta(minutes=20) + n * 6 * HOUR for n in range(3)]


def write_csv(directory: Path, archive_rows: list[tuple[str, str, str, int, int]]) -> None:
    with (directory / "band_hourly.csv").open("w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(
            ["bucket_start", "band", "mode", "observation_count", "unique_sender_count"]
        )
        writer.writerows(archive_rows)
    with (directory / "solar.csv").open("w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["observed_at", "observation_type", "value"])
        writer.writerow(["2026-11-06 06:00:00+00", "kp_index", "2.33"])


def test_the_export_files_load(tmp_path: Path) -> None:
    write_csv(
        tmp_path,
        [
            ("2026-11-06 06:00:00+00", "10m", "FT8", 5303, 177),
            ("2026-11-06 07:00:00+00", "10m", "FT8", 9000, 210),
            ("2026-11-06 07:00:00+00", "20m", "CW", 40, 9),
        ],
    )

    archive = Archive.from_csv(tmp_path)

    first = datetime(2026, 11, 6, 6, tzinfo=UTC)
    assert archive.bands == [("10m", "FT8"), ("20m", "CW")]
    assert archive.at(TEN, first) == HourlyActivity(first, 5303, 177)
    assert archive.collected == {first, first + HOUR}
    inputs = archive.load(TEN, first, first + HOUR)
    assert [r.reports for r in inputs.activity] == [5303]
    assert inputs.solar[0].value == 2.33


def test_the_command_prints_a_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rng = random.Random(3)
    rows = []
    for n in range(36 * 24):
        hour = START + n * HOUR
        opened = rng.random() < true_probability(hour)
        rows.append(
            (
                hour.strftime("%Y-%m-%d %H:%M:%S+00"),
                "10m",
                "FT8",
                int(rng.uniform(3000, 6000) if opened else rng.uniform(50, 400)),
                30,
            )
        )
    write_csv(tmp_path, rows)
    json_path = tmp_path / "scores.json"

    assert main(["--csv-dir", str(tmp_path), "--bands", "10m", "--json", str(json_path)]) == 0

    report = capsys.readouterr().out
    assert report.startswith("# Forecast backtest: 10m FT8, issued every 6 h")
    assert "| seasonal_baseline |" in report and "| persistence |" in report
    assert '"model": "seasonal_baseline"' in json_path.read_text()


def test_render_handles_a_model_with_nothing_scored() -> None:
    empty = ModelScore(
        model="voacap",
        forecasts=0,
        hours=0,
        brier=float("nan"),
        skill=None,
        base_rate=float("nan"),
        reliability=(),
        range_hours=0,
        range_coverage=None,
        stated_coverage=None,
        by_level={},
        unavailable={"no_history": 3},
    )

    report = render([empty], title="Empty")

    assert "| voacap | 0 | 0 |" in report
    assert "Not forecast: no_history (3)." in report
