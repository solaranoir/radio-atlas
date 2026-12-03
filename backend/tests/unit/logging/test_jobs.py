import io
import json
import logging
from collections.abc import Iterator

import pytest

from app.logging.jobs import consecutive_failures, job_run
from app.logging.logger import JsonFormatter


@pytest.fixture
def captured() -> Iterator[tuple[logging.Logger, io.StringIO]]:
    """A logger writing JSON lines to a buffer, as the worker does on Render."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("tests.jobs")
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.INFO)
    yield logger, stream
    logger.handlers = []


def _lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def _fail(logger: logging.Logger) -> None:
    with pytest.raises(RuntimeError), job_run(logger, "demo", operation="test"):
        raise RuntimeError("database unavailable")


def test_success_logs_start_and_completion_as_json(
    captured: tuple[logging.Logger, io.StringIO],
) -> None:
    logger, stream = captured

    with job_run(logger, "demo", operation="test", retry_in_seconds=60, window="w1") as run:
        run.record(rows=12)

    started, completed = _lines(stream)
    assert started["level"] == "INFO"
    assert started["message"] == "Job demo started"
    assert started["event"] == "job_started"
    assert {started["operation"], started["job"], started["window"]} == {"test", "demo", "w1"}
    assert completed["event"] == "job_completed"
    assert completed["run_id"] == started["run_id"]
    assert completed["rows"] == 12
    assert completed["window"] == "w1"
    assert isinstance(completed["duration_ms"], int)
    assert "recovered_after_failures" not in completed
    assert "taskName" not in completed


def test_failure_is_logged_with_error_details_and_reraised(
    captured: tuple[logging.Logger, io.StringIO],
) -> None:
    logger, stream = captured

    with (
        pytest.raises(RuntimeError),
        job_run(logger, "demo", operation="test", retry_in_seconds=3600) as run,
    ):
        run.record(rows=5)
        raise RuntimeError("database unavailable")

    started, failed = _lines(stream)
    assert failed["level"] == "ERROR"
    assert failed["event"] == "job_failed"
    assert failed["run_id"] == started["run_id"]
    assert failed["error_type"] == "RuntimeError"
    assert failed["error"] == "database unavailable"
    assert failed["rows"] == 5
    assert failed["consecutive_failures"] == 1
    assert failed["retry"] == "next_schedule"
    assert failed["retry_in_seconds"] == 3600
    assert "Traceback" in str(failed["exception"])


def test_consecutive_failures_count_up_and_reset_on_recovery(
    captured: tuple[logging.Logger, io.StringIO],
) -> None:
    logger, stream = captured

    _fail(logger)
    _fail(logger)
    assert consecutive_failures("demo") == 2
    with job_run(logger, "demo", operation="test"):
        pass

    lines = _lines(stream)
    assert [line["consecutive_failures"] for line in lines if line["event"] == "job_failed"] == [
        1,
        2,
    ]
    assert lines[-1]["recovered_after_failures"] == 2
    assert consecutive_failures("demo") == 0


def test_failures_are_counted_per_job(captured: tuple[logging.Logger, io.StringIO]) -> None:
    logger, _ = captured

    _fail(logger)
    with job_run(logger, "other", operation="test"):
        pass

    assert consecutive_failures("demo") == 1
    assert consecutive_failures("other") == 0


def test_warnings_complete_at_warning_level(captured: tuple[logging.Logger, io.StringIO]) -> None:
    logger, stream = captured

    with job_run(logger, "demo", operation="test") as run:
        run.warn("no stored baselines for some buckets")

    completed = _lines(stream)[-1]
    assert completed["level"] == "WARNING"
    assert completed["event"] == "job_completed"
    assert completed["warnings"] == ["no stored baselines for some buckets"]


def test_long_error_messages_are_truncated(captured: tuple[logging.Logger, io.StringIO]) -> None:
    logger, stream = captured

    with pytest.raises(ValueError), job_run(logger, "demo", operation="test"):
        raise ValueError("x" * 2000)

    assert len(str(_lines(stream)[-1]["error"])) == 500
