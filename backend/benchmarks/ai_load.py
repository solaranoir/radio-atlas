"""Load tests for the AI pipeline (Phase 4 Story 10.3). No paid calls.

Runs in one process, without a server or database: the real QSOStoryService
and GuardedModel over the mock provider with injected latency and failures,
and the real forecast API (via ASGI) over an in-memory history with injected
database latency. It measures what this code adds under concurrency:
de-duplication, caching, retries, timeouts and fallbacks.

    python -m benchmarks.ai_load            # full run, writes results/ai.json
    LOADTEST_AI_SCALE=0.1 python -m benchmarks.ai_load   # 10x shorter waits

``LOADTEST_AI_SCALE`` scales every injected latency and timeout together, so
shorter runs keep the same shape. Results are reported in scaled time.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import time
from collections import Counter
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import httpx

from app.ai.evidence.models import EvidenceBundle, EvidenceSubject
from app.ai.guard.budget import MemorySpendLedger
from app.ai.guard.guard import GuardedModel, GuardPolicy
from app.ai.guard.limits import RateLimits
from app.ai.prompts.library import PromptLibrary
from app.ai.providers.contracts import CompletionRequest, ProviderUnavailableError
from app.ai.providers.mock import MockLLMProvider
from app.ai.stories.repository import MemoryStoryRepository
from app.ai.stories.service import QSOStoryService, StoryResult
from app.forecast.cache import ForecastCache
from app.forecast.inputs import ForecastInputs
from app.forecast.models import BandTarget, StationTarget
from app.forecast.outcomes import HourlyActivity
from app.forecast.service import ForecastService, default_models, get_forecast_cache
from app.main import create_app
from benchmarks.common import summarize, write_results
from tests.unit.ai.evidence.test_evidence_models import band_evidence, bundle, solar_evidence
from tests.unit.ai.stories.test_story_contract import output

SCALE = float(os.environ.get("LOADTEST_AI_SCALE", "1"))
# A Haiku story takes a few seconds; the guard allows 60 s an attempt.
MODEL_SECONDS = 4.0 * SCALE
STORY_JSON = json.dumps(output())
SUBJECT = bundle([]).subject
SETTLED = SUBJECT.end_time + timedelta(hours=3)


class SlowProvider(MockLLMProvider):
    """The mock provider, with latency and overload failures injected."""

    def __init__(self, latency: float, failure_rate: float = 0.0, seed: int = 1) -> None:
        super().__init__(responder=lambda _: STORY_JSON, name="mock")
        self.latency = latency
        self.failure_rate = failure_rate
        self.rng = random.Random(seed)
        self.calls = 0
        self.in_flight = 0
        self.peak = 0

    async def stream(self, request: CompletionRequest):  # type: ignore[no-untyped-def]
        self.calls += 1
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        try:
            await asyncio.sleep(self.latency * self.rng.uniform(0.8, 1.2))
            if self.rng.random() < self.failure_rate:
                raise ProviderUnavailableError("overloaded", provider=self.name)
            async for event in super().stream(request):
                yield event
        finally:
            self.in_flight -= 1


def story_service(provider: SlowProvider, policy: GuardPolicy) -> QSOStoryService:
    def build(subject: EvidenceSubject, built_at: datetime) -> EvidenceBundle:
        return bundle([band_evidence(), solar_evidence()], subject=subject, built_at=built_at)

    return QSOStoryService(
        model=GuardedModel(provider, MemorySpendLedger(), policy),
        prompts=PromptLibrary.load(),
        repository=MemoryStoryRepository(),
        build_bundle=build,
        now=lambda: SETTLED,
    )


def subject(n: int) -> EvidenceSubject:
    """A distinct event per n: the same hour on different days."""

    shift = timedelta(days=n)
    return SUBJECT.model_copy(
        update={"start_time": SUBJECT.start_time - shift, "end_time": SUBJECT.end_time - shift}
    )


async def timed(call: Awaitable[StoryResult]) -> tuple[float, StoryResult]:
    started = time.monotonic()
    result = await call
    return time.monotonic() - started, result


def policy(**overrides: Any) -> GuardPolicy:
    values: dict[str, Any] = {
        "attempt_timeout_seconds": 60.0 * SCALE,
        "deadline_seconds": 120.0 * SCALE,
        "backoff_base_seconds": 1.0 * SCALE,
        "backoff_max_seconds": 8.0 * SCALE,
        "limits": RateLimits(visitor_calls=10),
    }
    values.update(overrides)
    return GuardPolicy(**values)


def report(
    timings: list[float], results: list[StoryResult], provider: SlowProvider
) -> dict[str, Any]:
    return {
        "latency": summarize(timings),
        "statuses": dict(Counter(r.status for r in results)),
        "reasons": dict(Counter(r.reason for r in results if r.reason)),
        "model_calls": provider.calls,
        "peak_concurrent_model_calls": provider.peak,
    }


async def stories_for_distinct_events(visitors: int) -> dict[str, Any]:
    """Each visitor asks for a different event: one model call each."""

    provider = SlowProvider(MODEL_SECONDS)
    service = story_service(provider, policy())
    runs = await asyncio.gather(
        *(timed(service.story_for(subject(n), visitor=f"v{n}")) for n in range(visitors))
    )
    return report([t for t, _ in runs], [r for _, r in runs], provider)


async def stories_for_one_event(visitors: int) -> dict[str, Any]:
    """Everyone asks for the same event at once (a popular anomaly)."""

    provider = SlowProvider(MODEL_SECONDS)
    service = story_service(provider, policy())
    first = await asyncio.gather(
        *(timed(service.story_for(SUBJECT, visitor=f"v{n}")) for n in range(visitors))
    )
    again = await asyncio.gather(
        *(timed(service.story_for(SUBJECT, visitor=f"w{n}")) for n in range(visitors))
    )
    return {
        "concurrent": report([t for t, _ in first], [r for _, r in first], provider),
        "afterwards_cached": summarize([t for t, _ in again]),
    }


async def stories_when_the_provider_is_slow(visitors: int) -> dict[str, Any]:
    """Every attempt takes longer than the attempt timeout."""

    provider = SlowProvider(latency=90.0 * SCALE)
    service = story_service(provider, policy())
    runs = await asyncio.gather(
        *(timed(service.story_for(subject(n), visitor=f"v{n}")) for n in range(visitors))
    )
    out = report([t for t, _ in runs], [r for _, r in runs], provider)
    out["deadline_seconds"] = 120.0 * SCALE
    return out


async def one_event_when_the_provider_is_slow(visitors: int) -> dict[str, Any]:
    """Everyone asks for the same event while the provider is too slow to answer."""

    provider = SlowProvider(latency=90.0 * SCALE)
    service = story_service(provider, policy())
    runs = await asyncio.gather(
        *(timed(service.story_for(SUBJECT, visitor=f"v{n}")) for n in range(visitors))
    )
    out = report([t for t, _ in runs], [r for _, r in runs], provider)
    out["deadline_seconds"] = 120.0 * SCALE
    return out


async def stories_when_the_provider_fails(visitors: int, rate: float) -> dict[str, Any]:
    """A share of attempts fail with overload errors and are retried."""

    provider = SlowProvider(MODEL_SECONDS, failure_rate=rate)
    service = story_service(provider, policy())
    runs = await asyncio.gather(
        *(timed(service.story_for(subject(n), visitor=f"v{n}")) for n in range(visitors))
    )
    out = report([t for t, _ in runs], [r for _, r in runs], provider)
    out["failure_rate"] = rate
    return out


# Forecasts

HOUR = timedelta(hours=1)
BANDS = [("20m", "FT8"), ("17m", "FT8"), ("15m", "FT8"), ("12m", "FT8"), ("10m", "FT8")]
# One forecast's history query on the 0.1-CPU database (assumed; see the doc).
DATABASE_SECONDS = 0.3 * SCALE


@dataclass
class History:
    loads: int = 0

    def __call__(
        self, target: BandTarget | StationTarget, start: datetime, through: datetime
    ) -> ForecastInputs:
        self.loads += 1
        time.sleep(DATABASE_SECONDS)  # Runs in a worker thread, as the real query does.
        hours = [start + n * HOUR for n in range(int((through - start) / HOUR))]
        rows = [HourlyActivity(h, 40_000 if 12 <= h.hour < 18 else 2_000, 100) for h in hours]
        return ForecastInputs(target, start, through, activity=rows, collected=frozenset(hours))


async def forecasts(clients: int, rounds: int) -> dict[str, Any]:
    """Concurrent clients loading every band's forecast, cold then warm."""

    now = datetime.now(UTC)
    history = History()
    cache = ForecastCache(
        ForecastService(
            default_models(), default="seasonal_baseline", load=history, now=lambda: now
        ),
        now=lambda: now,
    )
    app = create_app()
    app.dependency_overrides[get_forecast_cache] = lambda: cache
    transport = httpx.ASGITransport(app=app)

    async def one(client: httpx.AsyncClient) -> tuple[float, int]:
        started = time.monotonic()
        response = await client.get("/api/v1/forecasts/bands")
        return time.monotonic() - started, response.status_code

    results: dict[str, Any] = {"clients": clients}
    with patch("app.api.routes.forecasts._active", return_value=BANDS):
        async with httpx.AsyncClient(transport=transport, base_url="http://load") as client:
            for name in ["cold", *(f"warm_{n}" for n in range(1, rounds))]:
                runs = await asyncio.gather(*(one(client) for _ in range(clients)))
                results[name] = {
                    "latency": summarize([t for t, _ in runs]),
                    "statuses": dict(Counter(status for _, status in runs)),
                    "history_loads_so_far": history.loads,
                }
    return results


async def run(scale_note: str) -> dict[str, Any]:
    return {
        "scale": SCALE,
        "note": scale_note,
        "model_seconds": MODEL_SECONDS,
        "stories": {
            "distinct_events_20": await stories_for_distinct_events(20),
            "one_event_100": await stories_for_one_event(100),
            "provider_slower_than_timeout_10": await stories_when_the_provider_is_slow(10),
            "one_event_provider_slow_50": await one_event_when_the_provider_is_slow(50),
            "provider_failing_30_percent_20": await stories_when_the_provider_fails(20, 0.3),
        },
        "forecasts": await forecasts(clients=50, rounds=3),
    }


def main() -> None:
    note = "All times in seconds of scaled time; multiply latencies by 1/scale for real time."
    results = asyncio.run(run(note))
    write_results("ai" if SCALE == 1 else f"ai-scale-{SCALE:g}", results)


if __name__ == "__main__":
    main()
