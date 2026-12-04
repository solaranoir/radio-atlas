"""Shared settings and helpers for the load tests."""

from __future__ import annotations

import json
import math
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine

# The seeded production-like day. Its rollups are copied to the days before it.
DAY = datetime(2026, 11, 29, tzinfo=UTC)
DAY_END = DAY + timedelta(days=1)
API_URL = os.environ.get("LOADTEST_API_URL", "http://api:8000")
RESULTS = Path(__file__).parent / "results"


def engine() -> Engine:
    url = os.environ["RADIO_ATLAS_DATABASE_URL"]
    if not url.endswith("/radio_atlas_loadtest"):
        raise SystemExit("Load tests only run against the disposable radio_atlas_loadtest database")
    return create_engine(url)


def env_int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(math.ceil(fraction * len(ordered)), 1) - 1]


def summarize(values: list[float]) -> dict[str, float | int | None]:
    """Count, p50, p95 and max, rounded to milliseconds when given seconds."""

    def ms(value: float | None) -> float | None:
        return None if value is None else round(value * 1000, 1)

    return {
        "count": len(values),
        "p50_ms": ms(percentile(values, 0.5)),
        "p95_ms": ms(percentile(values, 0.95)),
        "max_ms": ms(max(values) if values else None),
    }


def write_results(name: str, results: dict[str, Any]) -> Path:
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{name}.json"
    results = {"recorded_at": datetime.now(UTC).isoformat(timespec="seconds"), **results}
    path.write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=2))
    return path
