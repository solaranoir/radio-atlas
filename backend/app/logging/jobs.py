"""Structured lifecycle logs for scheduled worker jobs.

Every scheduled job (aggregation, anomaly scoring, baseline refresh, spot
retention, replay session cleanup) runs inside ``job_run``. Each run logs:

- ``job_started`` with the job name and a run id,
- then either ``job_completed`` (duration, record counts, any warnings) or
  ``job_failed`` (duration, error type and message, how many runs of this job
  have failed in a row, and when it will next be attempted).

Jobs are not retried within a run. Each is idempotent and its next scheduled
run re-covers the same window, so a failure is retried by that run;
``consecutive_failures`` and ``recovered_after_failures`` make a run of
failures, and its end, visible in the logs. Field names are documented in
``backend/docs/architecture/Job_Logging.md``.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from app.logging.context import log_context
from app.observability.metrics import record_job_run
from app.observability.tracing import start_span

_failures: dict[str, int] = {}
_failures_lock = threading.Lock()


@dataclass
class JobRun:
    """Handle for the running job: record counts and warnings for the final log."""

    job: str
    run_id: str
    counts: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def record(self, **counts: Any) -> None:
        self.counts.update(counts)

    def warn(self, warning: str) -> None:
        """Log the completion at WARNING level and include ``warning``."""
        self.warnings.append(warning)


def consecutive_failures(job: str) -> int:
    with _failures_lock:
        return _failures.get(job, 0)


def reset_failure_counts() -> None:
    """For tests: forget all recorded failures."""
    with _failures_lock:
        _failures.clear()


@contextmanager
def job_run(
    logger: logging.Logger,
    job: str,
    *,
    operation: str,
    retry_in_seconds: float | None = None,
    **fields: Any,
) -> Iterator[JobRun]:
    """Log the start and outcome of one job run. Exceptions are logged and re-raised.

    ``operation`` groups related jobs (``aggregation``, ``anomalies``,
    ``retention``, ``replay_cleanup``). ``fields`` are added to every log line
    of the run. ``retry_in_seconds`` is the schedule interval, reported on
    failure as when the job will next be attempted.
    """

    run = JobRun(job=job, run_id=uuid.uuid4().hex[:12])
    base = {"operation": operation, "job": job, "run_id": run.run_id, **fields}
    with (
        start_span(
            f"job.{job}",
            tracer_name="radio_atlas.worker",
            attributes={"job.name": job, "job.operation": operation, "job.run_id": run.run_id},
        ) as span,
        log_context(operation=operation, job=job, run_id=run.run_id),
    ):
        logger.info(f"Job {job} started", extra={"event": "job_started", **base})
        started = time.monotonic()
        try:
            yield run
        except Exception as error:
            duration_seconds = time.monotonic() - started
            duration_ms = round(duration_seconds * 1000)
            with _failures_lock:
                failures = _failures[job] = _failures.get(job, 0) + 1
            span.set_attribute("job.outcome", "failed")
            span.set_attribute("job.consecutive_failures", failures)
            record_job_run(
                job=job,
                operation=operation,
                outcome="failed",
                duration_seconds=duration_seconds,
                consecutive_failures=failures,
            )
            logger.error(
                f"Job {job} failed; will retry on next schedule",
                extra={
                    "event": "job_failed",
                    **base,
                    **run.counts,
                    "duration_ms": duration_ms,
                    "error_type": type(error).__name__,
                    "error": str(error)[:500],
                    "consecutive_failures": failures,
                    "retry": "next_schedule",
                    "retry_in_seconds": retry_in_seconds,
                },
                exc_info=True,
            )
            raise

        duration_seconds = time.monotonic() - started
        duration_ms = round(duration_seconds * 1000)
        with _failures_lock:
            recovered = _failures.pop(job, 0)
        record_job_run(
            job=job,
            operation=operation,
            outcome="completed_with_warnings" if run.warnings else "completed",
            duration_seconds=duration_seconds,
            consecutive_failures=0,
        )
        extra: dict[str, Any] = {
            "event": "job_completed",
            **base,
            **run.counts,
            "duration_ms": duration_ms,
        }
        if recovered:
            extra["recovered_after_failures"] = recovered
        if run.warnings:
            extra["warnings"] = run.warnings
        log = logger.warning if run.warnings else logger.info
        log(f"Job {job} completed", extra=extra)
