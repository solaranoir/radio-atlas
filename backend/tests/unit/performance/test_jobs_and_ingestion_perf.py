"""Unit tests for Phase 5 Story 5.4: background job, ingestion, and AI pipeline optimizations."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi import Response
from sqlalchemy.orm import Session

from app.ai.evidence.models import EvidenceBundle, EvidenceSubject
from app.ai.guard.budget import MemorySpendLedger
from app.ai.guard.guard import GuardedModel, GuardPolicy
from app.ai.prompts.library import PromptLibrary
from app.ai.providers.mock import MockLLMProvider
from app.ai.stories.repository import MemoryStoryRepository
from app.ai.stories.service import QSOStoryService
from app.analytics.aggregation.jobs import (
    run_daily_aggregation_from_hourly,
    run_daily_incremental_refresh,
)
from app.analytics.aggregation.queries import (
    build_daily_band_from_hourly_query,
    build_daily_station_from_hourly_query,
)
from app.analytics.aggregation.runtime import _daily
from app.api.routes.forecasts import FORECAST_CONCURRENCY_LIMIT
from app.api.routes.forecasts import run as run_forecasts
from app.config import get_settings
from app.forecast.cache import ForecastCache
from app.forecast.inputs import ForecastInputs
from app.forecast.models import BandTarget, StationTarget
from app.forecast.outcomes import HourlyActivity
from app.forecast.service import ForecastService, default_models
from app.providers.noaa import NOAAProvider
from app.services.http import JsonHttpClient
from tests.unit.ai.evidence.test_evidence_models import (
    END,
    band_evidence,
    bundle,
    solar_evidence,
)
from tests.unit.ai.stories.test_service import story_json

NOAA_FIXTURES: dict[str, Any] = {
    "/json/f107_cm_flux.json": [
        {
            "time_tag": "2026-12-01T18:00:00",
            "frequency": 2800,
            "flux": 148.2,
            "reporting_schedule": "Afternoon",
            "ninety_day_mean": 140.0,
        }
    ],
    "/json/planetary_k_index_1m.json": [
        {
            "time_tag": "2026-12-01T18:00:00",
            "kp_index": 2,
            "estimated_kp": 2.33,
            "kp": "2M",
        }
    ],
    "/json/solar-cycle/swpc_observed_ssn.json": [
        {
            "Obsdate": "2026-12-01",
            "swpc_ssn": 112,
        }
    ],
    "/json/ovation_aurora_latest.json": {
        "Observation Time": "2026-12-01T18:00:00Z",
        "Forecast Time": "2026-12-01T18:45:00Z",
        "coordinates": [[0, 65, 18]],
    },
    "/json/rtsw/rtsw_mag_1m.json": [
        {
            "time_tag": "2026-12-01T18:00:00",
            "bt": 5.2,
            "bz_gsm": -1.4,
            "overall_quality": 0,
        }
    ],
    "/json/rtsw/rtsw_wind_1m.json": [
        {
            "time_tag": "2026-12-01T18:00:00",
            "proton_speed": 420.5,
            "proton_density": 4.1,
            "proton_temperature": 95000.0,
            "overall_quality": 0,
        }
    ],
}


@pytest.mark.asyncio
async def test_http_client_conditional_cache_sends_etag_and_handles_304() -> None:
    calls = 0
    seen_if_none_match: list[str | None] = []
    seen_if_modified_since: list[str | None] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        seen_if_none_match.append(request.headers.get("if-none-match"))
        seen_if_modified_since.append(request.headers.get("if-modified-since"))

        if request.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304, request=request)

        return httpx.Response(
            200,
            json={"flux": 150.0},
            headers={
                "ETag": '"v1"',
                "Last-Modified": "Tue, 01 Dec 2026 18:00:00 GMT",
            },
            request=request,
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as raw_client:
        client = JsonHttpClient(client=raw_client, conditional_cache=True)
        first = await client.get_json("https://services.swpc.noaa.gov/json/f107_cm_flux.json")
        second = await client.get_json("https://services.swpc.noaa.gov/json/f107_cm_flux.json")

    assert first == {"flux": 150.0}
    assert second == {"flux": 150.0}
    assert calls == 2
    assert seen_if_none_match == [None, '"v1"']
    assert seen_if_modified_since == [None, "Tue, 01 Dec 2026 18:00:00 GMT"]
    assert client.cache_size == 1


@pytest.mark.asyncio
async def test_http_client_conditional_cache_evicts_lru_entries() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"path": request.url.path},
            headers={"ETag": f'"{request.url.path}"'},
            request=request,
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as raw_client:
        client = JsonHttpClient(client=raw_client, conditional_cache=True, max_cache_entries=2)
        await client.get_json("https://example.test/a")
        await client.get_json("https://example.test/b")
        await client.get_json("https://example.test/c")
        assert client.cache_size == 2
        client.clear_cache()
        assert client.cache_size == 0


@pytest.mark.asyncio
async def test_noaa_provider_fetches_all_six_feeds_concurrently_in_deterministic_order() -> None:
    delay_seconds = 0.04
    in_flight = 0
    max_in_flight = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(delay_seconds)
            return httpx.Response(200, json=NOAA_FIXTURES[request.url.path], request=request)
        finally:
            in_flight -= 1

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as raw_client:
        provider = NOAAProvider(
            http_client=JsonHttpClient(client=raw_client, conditional_cache=True),
            base_url="https://noaa.test",
        )
        started = perf_counter()
        observations = await provider.fetch()
        elapsed = perf_counter() - started

    assert len(observations) == 6
    assert max_in_flight >= 4
    # Sequential would be >= 6 * 0.04 = 0.24s; concurrent completes near 1x RTT.
    assert elapsed < delay_seconds * 3.5
    # Deterministic ordering: solar_flux, kp, sunspots, aurora, magnetic_field, solar_wind.
    assert "flux_sfu" in observations[0].data
    assert "kp_index" in observations[1].data
    assert "sunspot_number" in observations[2].data
    assert "cells" in observations[3].data
    assert "total_field_nt" in observations[4].data
    assert "proton_speed_kms" in observations[5].data


def test_daily_band_from_hourly_query_uses_hourly_table_and_weighted_snr() -> None:
    query = build_daily_band_from_hourly_query(
        start_time=datetime(2026, 12, 1, 0, 0, tzinfo=UTC),
        end_time=datetime(2026, 12, 2, 0, 0, tzinfo=UTC),
    )
    compiled = str(query.compile(compile_kwargs={"literal_binds": True}))

    assert "FROM analytics_band_hourly" in compiled
    assert "date_trunc('day', analytics_band_hourly.bucket_start)" in compiled
    assert "sum(analytics_band_hourly.observation_count)" in compiled
    assert "nullif(sum(analytics_band_hourly.snr_sample_count), 0)" in compiled


def test_daily_station_from_hourly_query_filters_direction_and_uses_hourly_table() -> None:
    query = build_daily_station_from_hourly_query(
        start_time=datetime(2026, 12, 1, 0, 0, tzinfo=UTC),
        end_time=datetime(2026, 12, 2, 0, 0, tzinfo=UTC),
        direction="receiver",
    )
    compiled = str(query.compile(compile_kwargs={"literal_binds": True}))

    assert "FROM analytics_station_hourly" in compiled
    assert "analytics_station_hourly.direction = 'receiver'" in compiled
    assert "sum(analytics_station_hourly.observation_count)" in compiled


def test_daily_aggregation_from_hourly_falls_back_to_raw_spots_when_incomplete() -> None:
    session = MagicMock(spec=Session)
    day = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)

    with (
        patch("app.analytics.aggregation.jobs.count_hourly_band_buckets", return_value=23),
        patch("app.analytics.aggregation.jobs.run_daily_aggregation") as raw_daily,
    ):
        run_daily_aggregation_from_hourly(session, bucket_start=day)

    raw_daily.assert_called_once_with(session, bucket_start=day)


def test_daily_aggregation_from_hourly_rolls_up_without_raw_spots_when_all_24_hours_present() -> (
    None
):
    session = MagicMock(spec=Session)
    day = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)

    with (
        patch("app.analytics.aggregation.jobs.count_hourly_band_buckets", return_value=24),
        patch("app.analytics.aggregation.jobs.run_daily_aggregation") as raw_daily,
    ):
        run_daily_aggregation_from_hourly(session, bucket_start=day)

    raw_daily.assert_not_called()
    # Band + sender + receiver queries + leaderboard delete & insert = 5 statements.
    assert session.execute.call_count == 5


def test_daily_incremental_refresh_uses_from_hourly_when_enabled() -> None:
    session = MagicMock(spec=Session)

    with (
        patch("app.analytics.aggregation.jobs.lock_rollup_day"),
        patch("app.analytics.aggregation.jobs.is_day_retained", return_value=False),
        patch("app.analytics.aggregation.jobs.run_daily_aggregation_from_hourly") as from_hourly,
        patch("app.analytics.aggregation.jobs.run_daily_aggregation") as raw_daily,
    ):
        run_daily_incremental_refresh(
            session,
            now=datetime(2026, 12, 3, 1, 0, tzinfo=UTC),
            lookback_days=2,
            from_hourly=True,
        )

    assert from_hourly.call_count == 2
    raw_daily.assert_not_called()


def test_runtime_daily_respects_daily_from_hourly_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    session = MagicMock(spec=Session)
    monkeypatch.setenv("RADIO_ATLAS_DAILY_FROM_HOURLY_ENABLED", "true")
    get_settings.cache_clear()
    try:
        with patch("app.analytics.aggregation.runtime.run_daily_incremental_refresh") as refresh:
            _daily(session, now=datetime(2026, 12, 3, 0, 0, tzinfo=UTC))
        assert refresh.call_args.kwargs["from_hourly"] is True
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_forecast_route_runs_multiple_targets_concurrently_with_bounded_limit() -> None:
    now = datetime(2026, 12, 6, 10, 20, tzinfo=UTC)
    hour = timedelta(hours=1)
    targets: list[BandTarget | StationTarget] = [
        BandTarget(band=band, mode="FT8") for band in ("40m", "20m", "17m", "15m", "12m", "10m")
    ]
    active_loads = 0
    max_active_loads = 0
    delay_seconds = 0.03

    def slow_history(
        target: BandTarget | StationTarget, start: datetime, through: datetime
    ) -> ForecastInputs:
        hours = [start + n * hour for n in range(int((through - start) / hour))]
        rows = [HourlyActivity(h, 4000 if 12 <= h.hour < 18 else 100, 50) for h in hours]
        return ForecastInputs(target, start, through, activity=rows, collected=frozenset(hours))

    class SlowCache(ForecastCache):
        async def forecast(
            self,
            target: BandTarget | StationTarget,
            *,
            horizon_hours: int,
            model: str | None = None,
        ) -> Any:
            nonlocal active_loads, max_active_loads
            active_loads += 1
            max_active_loads = max(max_active_loads, active_loads)
            try:
                await asyncio.sleep(delay_seconds)
                return await super().forecast(target, horizon_hours=horizon_hours, model=model)
            finally:
                active_loads -= 1

    service = ForecastService(
        default_models(), default="seasonal_baseline", load=slow_history, now=lambda: now
    )
    cache = SlowCache(service, now=lambda: now)
    response = Response()

    started = perf_counter()
    result = await run_forecasts(cache, targets, 6, None, response)
    elapsed = perf_counter() - started

    assert [f.target.label for f in result.forecasts] == [t.label() for t in targets]
    assert result.unavailable == []
    assert 2 <= max_active_loads <= FORECAST_CONCURRENCY_LIMIT
    # 6 targets with concurrency 4 takes ~2 batches (~0.06s) rather than 6x (~0.18s).
    assert elapsed < delay_seconds * 4.5


@pytest.mark.asyncio
async def test_qso_story_service_settled_lru_cache_avoids_repeat_repository_reads() -> None:
    subject = bundle([]).subject
    settled_now = END + timedelta(hours=3)

    class TrackingStoryRepository(MemoryStoryRepository):
        def __init__(self) -> None:
            super().__init__()
            self.latest_calls = 0
            self.get_calls = 0

        async def latest(self, subject_key: str, template: str, model: str) -> Any:
            self.latest_calls += 1
            return await super().latest(subject_key, template, model)

        async def get(self, story_id: Any) -> Any:
            self.get_calls += 1
            return await super().get(story_id)

    repo = TrackingStoryRepository()

    def build_evidence_bundle(subj: EvidenceSubject, built_at: datetime) -> EvidenceBundle:
        return bundle([band_evidence(), solar_evidence()], subject=subj, built_at=built_at)

    service = QSOStoryService(
        model=GuardedModel(
            MockLLMProvider([story_json(), story_json(headline="Regenerated story")]),
            MemorySpendLedger(),
            GuardPolicy(),
        ),
        prompts=PromptLibrary.load(),
        repository=repo,
        build_bundle=build_evidence_bundle,
        now=lambda: settled_now,
        settled_cache_size=16,
    )

    first = await service.story_for(subject, visitor="v1")
    second = await service.story_for(subject, visitor="v2")
    third = await service.story_for(subject, visitor="v3")
    assert first.story is not None
    fetched_by_id = await service.get(first.story.id)

    assert not first.cached
    assert second.cached and third.cached
    assert second.story == first.story and third.story == first.story
    assert fetched_by_id == first.story
    # Only the initial miss consulted the repository; repeat reads hit the in-memory LRU.
    assert repo.latest_calls == 1
    assert repo.get_calls == 0

    # Regeneration invalidates the previous settled entry and caches the new settled story.
    regenerated = await service.story_for(subject, visitor="v1", regenerate=True)
    after_regen = await service.story_for(subject, visitor="v2")
    assert not regenerated.cached
    assert regenerated.story is not None
    assert regenerated.story.headline == "Regenerated story"
    assert after_regen.cached and after_regen.story == regenerated.story
    assert repo.latest_calls == 1
