"""Before-vs-after backend performance benchmark harness (Phase 5 Story 5.5, #218)."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Any

import httpx
from fastapi import Response
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.ai.evidence.models import EvidenceBundle, EvidenceSubject
from app.ai.guard.budget import MemorySpendLedger
from app.ai.guard.guard import GuardedModel, GuardPolicy
from app.ai.prompts.library import PromptLibrary
from app.ai.providers.mock import MockLLMProvider
from app.ai.stories.repository import MemoryStoryRepository
from app.ai.stories.service import QSOStoryService
from app.analytics.aggregation.live import LiveRollups
from app.analytics.statistics.metrics import BandActivityMetrics, SignalQualityMetrics
from app.analytics.statistics.service import BandRollup, BandStatistics
from app.api.dependencies import get_statistics_service
from app.api.routes.forecasts import run as run_forecasts
from app.domain import SpotObservation
from app.forecast.cache import ForecastCache
from app.forecast.inputs import ForecastInputs
from app.forecast.models import BandTarget, StationTarget
from app.forecast.outcomes import HourlyActivity
from app.forecast.service import ForecastService, default_models
from app.infrastructure.database.base import Base
from app.infrastructure.database.session import create_session, get_engine
from app.main import create_app
from app.observations.deduplication import observation_key
from app.performance.profiler import (
    audit_redundant_indexes,
    benchmark_callable,
    summarize_latencies,
)
from app.providers.noaa import NOAAProvider
from app.services.http import JsonHttpClient

NOAA_SAMPLE_PAYLOADS: dict[str, Any] = {
    "/json/f107_cm_flux.json": [
        {
            "time_tag": "2026-12-24T00:00:00Z",
            "frequency": 2800,
            "flux": 150.0,
            "reporting_schedule": "Noon",
            "ninety_day_mean": 145.0,
        }
    ],
    "/json/planetary_k_index_1m.json": [
        {
            "time_tag": "2026-12-24T00:00:00Z",
            "kp_index": 2,
            "estimated_kp": 2.33,
            "kp": "2+",
        }
    ],
    "/json/solar-cycle/swpc_observed_ssn.json": [
        {"Obsdate": "2026-12-24", "swpc_ssn": 120},
    ],
    "/json/ovation_aurora_latest.json": {
        "Observation Time": "2026-12-24T00:00:00Z",
        "Forecast Time": "2026-12-24T00:30:00Z",
        "coordinates": [[0, 65, 10]],
    },
    "/json/rtsw/rtsw_mag_1m.json": [
        {
            "time_tag": "2026-12-24T00:00:00Z",
            "bt": 4.2,
            "bz_gsm": -2.1,
            "overall_quality": 0,
        }
    ],
    "/json/rtsw/rtsw_wind_1m.json": [
        {
            "time_tag": "2026-12-24T00:00:00Z",
            "proton_speed": 410.0,
            "proton_density": 5.5,
            "proton_temperature": 85000.0,
            "overall_quality": 0,
        }
    ],
}


def benchmark_api_response_cache(
    *,
    simulated_db_ms: float = 20.0,
    preset_count: int = 6,
    rounds: int = 10,
) -> dict[str, Any]:
    """Compare uncached (Cache-Control: no-cache) vs cached statistics dashboard load."""

    class SlowStatsService:
        def __init__(self) -> None:
            self.calls = 0

        def get_band_statistics_series(
            self,
            **_kwargs: object,
        ) -> list[tuple[BandRollup, BandStatistics]]:
            self.calls += 1
            time.sleep(simulated_db_ms / 1000.0)
            rollup = BandRollup(
                bucket_start=datetime(2026, 12, 24, 0, 0, tzinfo=UTC),
                band="20m",
                mode="FT8",
                observation_count=500,
                unique_sender_count=100,
                unique_receiver_count=50,
                snr_sample_count=450,
                snr_min_db=-20,
                snr_max_db=10,
                snr_avg_db=-6.5,
            )
            stats = BandStatistics(
                activity=BandActivityMetrics(
                    observation_count=500,
                    active_station_count=150,
                    baseline_observation_count=400.0,
                    opening_strength=1.25,
                ),
                signal_quality=SignalQualityMetrics(
                    snr_sample_count=450,
                    snr_coverage=0.9,
                    average_snr_db=-6.5,
                    minimum_snr_db=-20,
                    maximum_snr_db=10,
                ),
            )
            return [(rollup, stats)]

    presets = [
        {
            "start_time": f"2026-12-{18 + i:02d}T00:00:00Z",
            "end_time": f"2026-12-{19 + i:02d}T00:00:00Z",
            "resolution": "hour",
        }
        for i in range(preset_count)
    ]
    total_requests = preset_count * rounds

    baseline_service = SlowStatsService()
    baseline_app = create_app()
    baseline_app.dependency_overrides[get_statistics_service] = lambda: baseline_service
    baseline_client = TestClient(baseline_app)
    before_samples: list[float] = []
    for i in range(total_requests):
        started = perf_counter()
        resp = baseline_client.get(
            "/api/v1/statistics/bands",
            params=presets[i % preset_count],
            headers={"Cache-Control": "no-cache"},
        )
        assert resp.status_code == 200
        before_samples.append((perf_counter() - started) * 1000.0)

    cached_service = SlowStatsService()
    cached_app = create_app()
    cached_app.dependency_overrides[get_statistics_service] = lambda: cached_service
    cached_client = TestClient(cached_app)
    after_samples: list[float] = []
    cache_hits = 0
    for i in range(total_requests):
        started = perf_counter()
        resp = cached_client.get(
            "/api/v1/statistics/bands",
            params=presets[i % preset_count],
        )
        assert resp.status_code == 200
        if resp.headers.get("X-Cache") == "HIT":
            cache_hits += 1
        after_samples.append((perf_counter() - started) * 1000.0)

    before_summary = summarize_latencies(before_samples)
    after_summary = summarize_latencies(after_samples)
    hit_rate = cache_hits / total_requests

    return {
        "simulated_db_ms": simulated_db_ms,
        "total_requests": total_requests,
        "before_uncached": {
            "latency_ms": before_summary.as_dict(),
            "db_queries": baseline_service.calls,
        },
        "after_cached": {
            "latency_ms": after_summary.as_dict(),
            "db_queries": cached_service.calls,
            "cache_hits": cache_hits,
            "hit_rate": round(hit_rate, 4),
        },
        "p50_speedup": round(before_summary.p50_ms / max(after_summary.p50_ms, 1e-6), 2),
        "db_query_reduction_pct": round(
            (1.0 - cached_service.calls / max(baseline_service.calls, 1)) * 100.0,
            2,
        ),
    }


def benchmark_session_factory(iterations: int = 500) -> dict[str, Any]:
    """Compare uncached sessionmaker allocation vs cached get_session_factory()."""

    engine = get_engine()

    def uncached_session() -> None:
        factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        session = factory()
        session.close()

    def cached_session() -> None:
        session = create_session()
        session.close()

    before = benchmark_callable(uncached_session, iterations=iterations)
    after = benchmark_callable(cached_session, iterations=iterations)
    return {
        "iterations": iterations,
        "before_uncached_ms": before.as_dict(),
        "after_cached_ms": after.as_dict(),
        "mean_speedup": round(before.mean_ms / max(after.mean_ms, 1e-6), 2),
    }


async def benchmark_noaa_polling(simulated_rtt_ms: float = 40.0) -> dict[str, Any]:
    """Compare sequential 6-feed polling vs concurrent polling + HTTP 304 conditional cache."""

    bytes_transferred_full = 0
    bytes_transferred_304 = 0
    status_304_count = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal bytes_transferred_full, bytes_transferred_304, status_304_count
        await asyncio.sleep(simulated_rtt_ms / 1000.0)
        etag = f'"{request.url.path}-v1"'
        if request.headers.get("if-none-match") == etag:
            status_304_count += 1
            return httpx.Response(304, request=request)
        body = json.dumps(NOAA_SAMPLE_PAYLOADS[request.url.path]).encode("utf-8")
        bytes_transferred_full += len(body)
        return httpx.Response(
            200,
            content=body,
            headers={"Content-Type": "application/json", "ETag": etag},
            request=request,
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as raw_client:
        seq_client = JsonHttpClient(client=raw_client, conditional_cache=False)
        seq_provider = NOAAProvider(http_client=seq_client, base_url="https://noaa.test")
        t0 = perf_counter()
        await seq_provider._fetch_solar_flux()
        await seq_provider._fetch_kp()
        await seq_provider._fetch_sunspots()
        await seq_provider._fetch_aurora()
        await seq_provider._fetch_magnetic_field()
        await seq_provider._fetch_solar_wind()
        before_ms = (perf_counter() - t0) * 1000.0

        bytes_transferred_full = 0
        cond_client = JsonHttpClient(client=raw_client, conditional_cache=True)
        conc_provider = NOAAProvider(http_client=cond_client, base_url="https://noaa.test")

        t1 = perf_counter()
        obs_cold = await conc_provider.fetch()
        after_cold_ms = (perf_counter() - t1) * 1000.0
        cold_bytes = bytes_transferred_full

        bytes_transferred_full = 0
        t2 = perf_counter()
        obs_304 = await conc_provider.fetch()
        after_304_ms = (perf_counter() - t2) * 1000.0
        bytes_transferred_304 = bytes_transferred_full

    assert len(obs_cold) == 6 and len(obs_304) == 6
    return {
        "simulated_feed_rtt_ms": simulated_rtt_ms,
        "feeds_count": 6,
        "before_sequential_ms": round(before_ms, 2),
        "after_concurrent_cold_ms": round(after_cold_ms, 2),
        "after_concurrent_304_ms": round(after_304_ms, 2),
        "concurrent_speedup": round(before_ms / max(after_cold_ms, 1e-6), 2),
        "cold_payload_bytes": cold_bytes,
        "warm_304_payload_bytes": bytes_transferred_304,
        "warm_304_responses": status_304_count,
    }


async def benchmark_forecast_concurrency(
    *,
    band_count: int = 6,
    simulated_load_ms: float = 25.0,
) -> dict[str, Any]:
    """Compare serial multi-band forecast evaluation vs bounded concurrent forecasts.run()."""

    now = datetime(2026, 12, 6, 10, 20, tzinfo=UTC)
    hour = timedelta(hours=1)
    bands = ("40m", "30m", "20m", "17m", "15m", "12m", "10m")[:band_count]
    targets: list[BandTarget | StationTarget] = [BandTarget(band=b, mode="FT8") for b in bands]

    def load_history(
        target: BandTarget | StationTarget, start: datetime, through: datetime
    ) -> ForecastInputs:
        hours = [start + n * hour for n in range(int((through - start) / hour))]
        rows = [HourlyActivity(h, 4000 if 12 <= h.hour < 18 else 100, 50) for h in hours]
        return ForecastInputs(target, start, through, activity=rows, collected=frozenset(hours))

    class SlowForecastCache(ForecastCache):
        async def forecast(
            self,
            target: BandTarget | StationTarget,
            *,
            horizon_hours: int,
            model: str | None = None,
        ) -> Any:
            await asyncio.sleep(simulated_load_ms / 1000.0)
            return await super().forecast(target, horizon_hours=horizon_hours, model=model)

    serial_cache = SlowForecastCache(
        ForecastService(
            default_models(), default="seasonal_baseline", load=load_history, now=lambda: now
        ),
        now=lambda: now,
    )
    t0 = perf_counter()
    for target in targets:
        await serial_cache.forecast(target, horizon_hours=6)
    before_ms = (perf_counter() - t0) * 1000.0

    concurrent_cache = SlowForecastCache(
        ForecastService(
            default_models(), default="seasonal_baseline", load=load_history, now=lambda: now
        ),
        now=lambda: now,
    )
    t1 = perf_counter()
    result = await run_forecasts(concurrent_cache, targets, 6, None, Response())
    after_ms = (perf_counter() - t1) * 1000.0
    assert len(result.forecasts) == band_count

    return {
        "band_count": band_count,
        "simulated_load_ms": simulated_load_ms,
        "before_serial_ms": round(before_ms, 2),
        "after_concurrent_ms": round(after_ms, 2),
        "speedup": round(before_ms / max(after_ms, 1e-6), 2),
    }


async def benchmark_settled_story_cache(
    *,
    simulated_db_ms: float = 10.0,
    repeat_reads: int = 20,
) -> dict[str, Any]:
    """Compare uncached vs settled-LRU-cached QSOStoryService repeat reads."""

    start = datetime(2026, 11, 20, 14, 0, tzinfo=UTC)
    end = datetime(2026, 11, 20, 15, 0, tzinfo=UTC)
    settled_now = end + timedelta(hours=3)
    anomaly_id = uuid.UUID("6f1c0a52-8d3e-5b7a-9c41-2e8f0d6b3a17")
    raw_items: list[dict[str, Any]] = [
        {
            "kind": "band_activity",
            "statement": "20m FT8 had 41,230 reports from 1,812 senders, 14:00-15:00 UTC.",
            "window_start": start,
            "window_end": end,
            "metrics": [
                {"name": "observation_count", "value": 41230, "expected": 28900.0},
                {"name": "unique_sender_count", "value": 1812},
                {"name": "snr_avg_db", "value": -11.4, "unit": "dB"},
            ],
            "source": {
                "type": "rollup",
                "table": "analytics_band_hourly",
                "bucket_start": start,
                "bucket_end": end,
            },
            "observations": {
                "kind": "spots",
                "start_time": start,
                "end_time": end,
                "filters": {"band": "20m", "mode": "FT8"},
                "retained": True,
            },
            "confidence": {"level": "high", "sample_count": 41230, "coverage": 1.0},
        },
        {
            "kind": "solar_condition",
            "statement": "Kp reached 7 (G3 storm) at 14:40 UTC.",
            "window_start": start,
            "window_end": end,
            "metrics": [{"name": "kp_max", "value": 7.0}],
            "source": {"type": "observations"},
            "observations": {
                "kind": "solar_conditions",
                "start_time": start,
                "end_time": end,
                "filters": {"observation_type": "kp_index"},
                "retained": True,
            },
            "confidence": {"level": "high", "sample_count": 2},
        },
    ]
    seed_bundle = EvidenceBundle.model_validate(
        {
            "subject": {
                "type": "anomaly",
                "start_time": start,
                "end_time": end,
                "anomaly_id": anomaly_id,
                "band": "20m",
                "mode": "FT8",
            },
            "items": raw_items,
            "builder_version": "evidence-builder-1",
            "built_at": settled_now,
        }
    )
    subject = seed_bundle.subject
    valid_story = json.dumps(
        {
            "headline": "20m FT8 surge during Kp 7 disturbance",
            "sections": [
                {
                    "kind": "observation",
                    "text": (
                        "20m FT8 had 41,230 reports from 1,812 senders between 14:00 and 15:00 UTC."
                    ),
                    "citations": [1],
                },
                {
                    "kind": "explanation",
                    "text": "Kp reached 7 at 14:40 UTC.",
                    "citations": [2],
                },
                {
                    "kind": "context",
                    "text": "The Kp index measures geomagnetic disturbance.",
                    "citations": [],
                },
            ],
            "confidence": "high",
            "enough_evidence": True,
            "limitations": "Hourly rollups do not capture individual path geometry.",
        }
    )

    class SlowStoryRepository(MemoryStoryRepository):
        def __init__(self) -> None:
            super().__init__()
            self.latest_calls = 0

        async def latest(self, subject_key: str, template: str, model: str) -> Any:
            self.latest_calls += 1
            await asyncio.sleep(simulated_db_ms / 1000.0)
            return await super().latest(subject_key, template, model)

    def build_bundle(subj: EvidenceSubject, built_at: datetime) -> EvidenceBundle:
        return seed_bundle.model_copy(update={"subject": subj, "built_at": built_at})

    async def measure(cache_size: int) -> tuple[list[float], int]:
        repo = SlowStoryRepository()
        service = QSOStoryService(
            model=GuardedModel(
                MockLLMProvider([valid_story]),
                MemorySpendLedger(),
                GuardPolicy(),
            ),
            prompts=PromptLibrary.load(),
            repository=repo,
            build_bundle=build_bundle,
            now=lambda: settled_now,
            settled_cache_size=cache_size,
        )
        first = await service.story_for(subject, visitor="v0")
        assert first.story is not None
        latencies: list[float] = []
        for idx in range(repeat_reads):
            t0 = perf_counter()
            res = await service.story_for(subject, visitor=f"v{idx + 1}")
            assert res.cached
            latencies.append((perf_counter() - t0) * 1000.0)
        return latencies, repo.latest_calls

    before_latencies, before_db_calls = await measure(cache_size=0)
    after_latencies, after_db_calls = await measure(cache_size=256)
    before_summary = summarize_latencies(before_latencies)
    after_summary = summarize_latencies(after_latencies)

    return {
        "simulated_db_ms": simulated_db_ms,
        "repeat_reads": repeat_reads,
        "before_uncached": {
            "latency_ms": before_summary.as_dict(),
            "repository_reads": before_db_calls,
        },
        "after_lru_cached": {
            "latency_ms": after_summary.as_dict(),
            "repository_reads": after_db_calls,
        },
        "p50_speedup": round(before_summary.p50_ms / max(after_summary.p50_ms, 1e-6), 2),
    }


def benchmark_live_rollups_and_schema(spot_count: int = 5000) -> dict[str, Any]:
    """Measure deduplication + live rollup throughput and verify zero redundant indexes."""

    import app.infrastructure.database.models  # noqa: F401

    now = datetime(2026, 12, 24, 14, 0, tzinfo=UTC)
    spots = [
        SpotObservation(
            provider="psk_reporter",
            observed_at=now + timedelta(seconds=i % 3600),
            sender_callsign=f"K1A{i % 500:03d}",
            receiver_callsign=f"W6B{i % 200:03d}",
            sender_grid="FN42",
            receiver_grid="CM87",
            frequency_hz=14_074_000,
            band="20m",
            mode="FT8",
            snr_db=-8 + (i % 15),
        )
        for i in range(spot_count)
    ]

    t0 = perf_counter()
    keys = [observation_key(spot) for spot in spots]
    dedup_ms = (perf_counter() - t0) * 1000.0

    rollups = LiveRollups(started_at=now)
    t1 = perf_counter()
    rollups.add(spots)
    rollup_ms = (perf_counter() - t1) * 1000.0

    redundant = audit_redundant_indexes(Base.metadata)
    return {
        "spot_count": spot_count,
        "unique_keys": len(set(keys)),
        "dedup_ms": round(dedup_ms, 2),
        "dedup_spots_per_sec": round(spot_count / max(dedup_ms / 1000.0, 1e-6), 1),
        "live_rollup_ms": round(rollup_ms, 2),
        "live_rollup_us_per_spot": round((rollup_ms * 1000.0) / spot_count, 2),
        "redundant_index_count": len(redundant),
    }


async def run_all_benchmarks() -> dict[str, Any]:
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "api_response_cache": benchmark_api_response_cache(),
        "session_factory": benchmark_session_factory(),
        "noaa_polling": await benchmark_noaa_polling(),
        "forecast_concurrency": await benchmark_forecast_concurrency(),
        "settled_story_cache": await benchmark_settled_story_cache(),
        "live_rollups_and_schema": benchmark_live_rollups_and_schema(),
    }
