from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.orm import Session

from app.analytics.anomalies.anomalies_cli import format_report, main
from app.analytics.anomalies.config import DEFAULT_SCORING_CONFIG
from app.analytics.anomalies.detection import DetectionResult
from app.analytics.anomalies.scoring import score_solar

START = datetime(2026, 11, 1, tzinfo=UTC)
END = datetime(2026, 11, 3, tzinfo=UTC)


def _result(missing: bool = False) -> DetectionResult:
    storm = score_solar(
        resolution="hour",
        bucket_start=START,
        bucket_end=START + timedelta(hours=1),
        kp_max=7.0,
        config=DEFAULT_SCORING_CONFIG,
    )
    assert storm is not None
    return DetectionResult(
        resolution="hour",
        start=START,
        end=END,
        scored_buckets=48,
        radio_buckets=(),
        candidates=(storm,),
        missing_baselines=missing,
    )


def _factory(session: MagicMock) -> MagicMock:
    factory = MagicMock()
    factory.return_value.__enter__.return_value = session
    return factory


def test_report_summarizes_by_type_and_severity() -> None:
    report = format_report(_result(missing=True), persisted_only=True)

    assert "48 buckets scored; 1 events (0.5/day)" in report
    assert "| solar | major | 1 | 0.778 |" in report
    assert "observation_type=kp_index: 1" in report
    assert "Warning" in report


def test_dry_run_scores_with_computed_baselines(capsys: pytest.CaptureFixture[str]) -> None:
    session = MagicMock(spec=Session)
    with (
        patch("app.analytics.anomalies.anomalies_cli.create_session", _factory(session)),
        patch(
            "app.analytics.anomalies.anomalies_cli.score_window", return_value=_result()
        ) as score,
        patch("app.analytics.anomalies.anomalies_cli.refresh_anomalies") as refresh,
    ):
        assert main(["--start", "2026-11-01", "--end", "2026-11-03"]) == 0

    assert score.call_args.kwargs["baseline_source"] == "computed"
    assert score.call_args.kwargs["start"] == START
    refresh.assert_not_called()
    session.commit.assert_not_called()
    assert "Detector composite-v1." in capsys.readouterr().out


def test_write_backfills_and_commits() -> None:
    session = MagicMock(spec=Session)
    with (
        patch("app.analytics.anomalies.anomalies_cli.create_session", _factory(session)),
        patch(
            "app.analytics.anomalies.anomalies_cli.refresh_anomalies", return_value=_result()
        ) as refresh,
    ):
        assert main(["--start", "2026-11-01", "--end", "2026-11-03", "--write"]) == 0

    assert refresh.call_args.kwargs["baseline_source"] == "computed"
    session.commit.assert_called_once_with()


def test_rejects_empty_window() -> None:
    with pytest.raises(SystemExit):
        main(["--start", "2026-11-03", "--end", "2026-11-03"])


def test_known_events_report(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    events_csv = tmp_path / "events.csv"
    events_csv.write_text(
        "start,end,label,band\n2026-11-01T05:00:00Z,2026-11-01T06:00:00Z,opening,10m\n"
    )
    session = MagicMock(spec=Session)
    with (
        patch("app.analytics.anomalies.anomalies_cli.create_session", _factory(session)),
        patch("app.analytics.anomalies.anomalies_cli.score_window", return_value=_result()),
        patch(
            "app.analytics.anomalies.anomalies_cli.load_kp_readings",
            return_value=[(START, 7.0), (START + timedelta(hours=1), 3.0)],
        ),
    ):
        code = main(
            [
                "--start", "2026-11-01", "--end", "2026-11-03",
                "--events-csv", str(events_csv), "--kp-events",
            ]
        )  # fmt: skip

    out = capsys.readouterr().out
    assert code == 0
    # The solar candidate is not a radio detection, so neither event is detected.
    assert "Known events: 2; recall 0%" in out
    assert "| opening |" in out and "| kp>=5 |" in out
