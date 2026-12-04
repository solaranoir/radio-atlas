"""Time aggregation and retention on the seeded day, at Render's database limits.

- Hourly aggregation of the quietest, a typical and the busiest hour. Every
  hourly run of the worker re-aggregates the last two completed hours, so a
  run costs about two of these.
- Daily aggregation of the whole seeded day (statements capped by
  ``LOADTEST_STATEMENT_TIMEOUT_MINUTES``).
- Full-history aggregation: estimated by fitting seconds per spot to the
  sampled hours and applying it to every hour of the day.
- Retention deletion of the busiest hour in 10,000-row batches, extrapolated
  to the day. This deletes that hour's spots: run it last, and reseed before
  rerunning the other tests.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.analytics.aggregation.jobs import run_daily_aggregation, run_hourly_aggregation
from app.ingestion.retention import DEFAULT_DELETE_BATCH_SIZE, delete_spots_between
from benchmarks.common import DAY, engine, env_int, write_results

STATEMENT_TIMEOUT_MINUTES = env_int("LOADTEST_STATEMENT_TIMEOUT_MINUTES", 30)
# Which steps to run, e.g. "peak,daily,delete" to resume after a failure.
STEPS = os.environ.get("LOADTEST_AGGREGATION_STEPS", "quiet,typical,peak,daily,delete").split(",")


def failure(error: Exception) -> str:
    return f"{type(error).__name__}: {str(error).splitlines()[0]}"[:300]


def spots_per_hour(session: Session) -> dict[datetime, int]:
    rows = session.execute(
        text(
            """
            SELECT date_trunc('hour', observed_at) AS hour, count(*)
            FROM spots WHERE observed_at >= :day AND observed_at < :day + interval '1 day'
            GROUP BY 1 ORDER BY 1
            """
        ),
        {"day": DAY},
    ).all()
    return {hour: count for hour, count in rows}


def timed(label: str, action: Callable[[], None]) -> float:
    started = time.monotonic()
    action()
    elapsed = time.monotonic() - started
    print(f"{label}: {elapsed:.1f} s", flush=True)
    return elapsed


def main() -> None:
    db = engine()
    results: dict[str, object] = {}
    with Session(db) as session:
        session.execute(text(f"SET statement_timeout = '{STATEMENT_TIMEOUT_MINUTES}min'"))
        session.commit()
        counts = spots_per_hour(session)
        ordered = sorted(counts, key=counts.__getitem__)
        samples = {
            "quiet": ordered[0],
            "typical": ordered[len(ordered) // 2],
            "peak": ordered[-1],
        }

        hourly: dict[str, dict[str, float | int | str]] = {}
        for name, hour in samples.items():
            if name not in STEPS:
                continue

            def aggregate(hour: datetime = hour) -> None:
                run_hourly_aggregation(session, bucket_start=hour)
                session.commit()

            try:
                seconds = timed(f"hourly {name} {hour:%H}:00 ({counts[hour]:,} spots)", aggregate)
            except Exception as error:  # e.g. the database killed for memory
                session.rollback()
                hourly[name] = {
                    "hour": hour.isoformat(),
                    "spots": counts[hour],
                    "error": failure(error),
                }
                print(f"hourly {name} failed: {hourly[name]['error']}", flush=True)
                session.execute(text(f"SET statement_timeout = '{STATEMENT_TIMEOUT_MINUTES}min'"))
                continue
            hourly[name] = {
                "hour": hour.isoformat(),
                "spots": counts[hour],
                "seconds": round(seconds, 1),
                "spots_per_second": round(counts[hour] / seconds),
            }
        results["hourly_aggregation"] = hourly

        # Seconds per spot from the successful samples, weighted by volume.
        timed_hours = [h for h in hourly.values() if "seconds" in h]
        sampled_spots = sum(int(h["spots"]) for h in timed_hours)
        sampled_seconds = sum(float(h["seconds"]) for h in timed_hours)
        rate = sampled_seconds / sampled_spots if sampled_spots else float("nan")
        peak_two_hours = sorted(counts.values())[-2:]
        results["estimates"] = {
            "full_day_hourly_backfill_minutes": round(rate * sum(counts.values()) / 60, 1),
            "hourly_job_run_at_peak_minutes": round(rate * sum(peak_two_hours) / 60, 1),
            "basis": "sampled seconds per spot applied to every hour; the hourly job "
            "re-aggregates the last two completed hours",
        }

        def aggregate_day() -> None:
            run_daily_aggregation(session, bucket_start=DAY)
            session.commit()

        if "daily" in STEPS:
            try:
                day_seconds = timed(f"daily ({sum(counts.values()):,} spots)", aggregate_day)
                results["daily_aggregation"] = {
                    "spots": sum(counts.values()),
                    "seconds": round(day_seconds, 1),
                    "minutes": round(day_seconds / 60, 1),
                }
            except Exception as error:  # statement timeout, or the database killed
                session.rollback()
                results["daily_aggregation"] = {
                    "spots": sum(counts.values()),
                    "error": failure(error),
                    "statement_timeout_minutes": STATEMENT_TIMEOUT_MINUTES,
                }
                print(f"daily aggregation failed: {results['daily_aggregation']}", flush=True)

        peak = samples["peak"]
        deleted: list[int] = []

        def delete_peak() -> None:
            deleted.append(
                delete_spots_between(
                    session,
                    start_time=peak,
                    end_time=peak + timedelta(hours=1),
                    batch_size=DEFAULT_DELETE_BATCH_SIZE,
                )
            )

        if "delete" in STEPS:
            delete_seconds = timed(f"retention delete {peak:%H}:00", delete_peak)
            per_second = deleted[0] / delete_seconds
            results["retention_delete"] = {
                "hour": peak.isoformat(),
                "spots": deleted[0],
                "batch_size": DEFAULT_DELETE_BATCH_SIZE,
                "seconds": round(delete_seconds, 1),
                "spots_per_second": round(per_second),
                "estimated_day_minutes": round(sum(counts.values()) / per_second / 60, 1),
            }

    write_results("aggregation", results)


if __name__ == "__main__":
    main()
