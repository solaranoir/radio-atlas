"""Automated backend performance regression benchmarks (Phase 5 Story 5.5, #218)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import app.infrastructure.database.models  # noqa: F401
from app.infrastructure.database.base import Base
from app.performance.benchmarks import (
    benchmark_api_response_cache,
    benchmark_forecast_concurrency,
    benchmark_live_rollups_and_schema,
    benchmark_noaa_polling,
    benchmark_session_factory,
    benchmark_settled_story_cache,
)
from app.performance.profiler import audit_redundant_indexes

REPO_ROOT = Path(__file__).resolve().parents[4]


def test_api_response_cache_meets_hit_rate_and_speedup_budgets() -> None:
    report = benchmark_api_response_cache(simulated_db_ms=25.0, preset_count=3, rounds=10)

    assert report["after_cached"]["hit_rate"] >= 0.90
    assert report["db_query_reduction_pct"] >= 90.0
    assert report["p50_speedup"] >= 2.0


def test_cached_session_factory_improves_session_creation_speed() -> None:
    report = benchmark_session_factory(iterations=200)

    assert report["after_cached_ms"]["mean_ms"] < report["before_uncached_ms"]["mean_ms"]
    assert report["mean_speedup"] >= 1.5


@pytest.mark.asyncio
async def test_noaa_concurrent_polling_and_304_cache_meet_budgets() -> None:
    report = await benchmark_noaa_polling(simulated_rtt_ms=25.0)

    assert report["concurrent_speedup"] >= 2.5
    assert report["warm_304_responses"] == 6
    assert report["warm_304_payload_bytes"] == 0
    assert report["cold_payload_bytes"] > 0


@pytest.mark.asyncio
async def test_forecast_concurrency_speeds_up_multi_band_evaluation() -> None:
    report = await benchmark_forecast_concurrency(band_count=6, simulated_load_ms=25.0)

    assert report["speedup"] >= 1.6


@pytest.mark.asyncio
async def test_settled_story_lru_cache_eliminates_repeat_db_reads() -> None:
    report = await benchmark_settled_story_cache(simulated_db_ms=8.0, repeat_reads=10)

    # Only the initial miss before generation touches the repository.
    assert report["after_lru_cached"]["repository_reads"] == 1
    assert report["before_uncached"]["repository_reads"] == 11
    assert report["p50_speedup"] >= 10.0


def test_live_rollups_throughput_and_zero_redundant_indexes() -> None:
    report = benchmark_live_rollups_and_schema(spot_count=2000)

    assert report["redundant_index_count"] == 0
    assert audit_redundant_indexes(Base.metadata) == []
    assert report["dedup_spots_per_sec"] >= 10_000.0
    assert report["live_rollup_us_per_spot"] < 500.0


def test_render_database_connection_pool_stays_within_budget() -> None:
    text = (REPO_ROOT / "render.yaml").read_text(encoding="utf-8")
    pool_sizes = [
        int(m.group(1))
        for m in re.finditer(r"key:\s*RADIO_ATLAS_DB_POOL_SIZE\s*\n\s*value:\s*\"?(\d+)\"?", text)
    ]
    max_overflows = [
        int(m.group(1))
        for m in re.finditer(
            r"key:\s*RADIO_ATLAS_DB_MAX_OVERFLOW\s*\n\s*value:\s*\"?(\d+)\"?", text
        )
    ]
    assert len(pool_sizes) >= 2
    assert len(max_overflows) == len(pool_sizes)
    assert sum(pool_sizes) + sum(max_overflows) <= 10
