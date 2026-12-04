"""Concurrent dashboard users against the statistics API, at Render's limits.

Each simulated user loads the dashboard repeatedly: the band, station
(busiest 15) and solar-correlation requests in parallel, as the browser does,
cycling through the 24-hour, 7-day and 30-day presets that end on the seeded
day. Users start together and run for ``LOADTEST_STATISTICS_SECONDS`` per level.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections import defaultdict
from datetime import timedelta
from typing import Any

import httpx

from benchmarks.common import API_URL, DAY_END, env_int, summarize, write_results

LEVELS = [int(n) for n in os.environ.get("LOADTEST_STATISTICS_USERS", "1,5,10").split(",")]
SECONDS = env_int("LOADTEST_STATISTICS_SECONDS", 60)
TIMEOUT_SECONDS = 120.0
PRESETS = {
    "24h": (timedelta(hours=24), "hour"),
    "7d": (timedelta(days=7), "hour"),
    "30d": (timedelta(days=30), "day"),
}


def dashboard_requests(preset: str) -> dict[str, tuple[str, dict[str, Any]]]:
    span, resolution = PRESETS[preset]
    base = {
        "start_time": (DAY_END - span).isoformat(),
        "end_time": DAY_END.isoformat(),
        "resolution": resolution,
    }
    return {
        "bands": ("/api/v1/statistics/bands", base),
        "stations": ("/api/v1/statistics/stations", {**base, "limit": 15}),
        "solar": ("/api/v1/statistics/solar-correlation", {**base, "observation_type": "kp_index"}),
    }


async def user(
    client: httpx.AsyncClient,
    index: int,
    deadline: float,
    samples: dict[str, list[float]],
    errors: dict[str, int],
    dashboards: list[float],
) -> None:
    turn = index
    while time.monotonic() < deadline:
        preset = list(PRESETS)[turn % len(PRESETS)]
        turn += 1

        async def call(name: str, path: str, params: dict[str, Any], preset: str = preset) -> None:
            started = time.monotonic()
            try:
                response = await client.get(path, params=params)
                ok = response.status_code == 200
            except httpx.HTTPError:
                ok = False
            elapsed = time.monotonic() - started
            key = f"{name} {preset}"
            if ok:
                samples[key].append(elapsed)
            else:
                errors[key] += 1

        started = time.monotonic()
        await asyncio.gather(
            *(
                call(name, path, params)
                for name, (path, params) in dashboard_requests(preset).items()
            )
        )
        dashboards.append(time.monotonic() - started)


async def run_level(users: int) -> dict[str, Any]:
    samples: dict[str, list[float]] = defaultdict(list)
    errors: dict[str, int] = defaultdict(int)
    dashboards: list[float] = []
    limits = httpx.Limits(max_connections=users * 3)
    async with httpx.AsyncClient(
        base_url=API_URL, timeout=TIMEOUT_SECONDS, limits=limits
    ) as client:
        started = time.monotonic()
        deadline = started + SECONDS
        await asyncio.gather(
            *(user(client, i, deadline, samples, errors, dashboards) for i in range(users))
        )
        elapsed = time.monotonic() - started
    requests = sum(len(v) for v in samples.values()) + sum(errors.values())
    dashboard = summarize(dashboards)
    result = {
        "users": users,
        "seconds": round(elapsed, 1),
        "requests": requests,
        "errors": sum(errors.values()),
        "requests_per_second": round(requests / elapsed, 2),
        "dashboard_load": dashboard,
        "endpoints": {key: summarize(samples[key]) for key in sorted(samples)},
        "errors_by_endpoint": dict(errors),
    }
    print(
        f"{users} users: {requests} requests, {sum(errors.values())} errors, "
        f"dashboard p95 {dashboard['p95_ms']} ms",
        flush=True,
    )
    return result


async def main() -> None:
    async with httpx.AsyncClient(base_url=API_URL, timeout=TIMEOUT_SECONDS) as client:
        # Warm up: one dashboard per preset, not measured.
        for preset in PRESETS:
            for path, params in dashboard_requests(preset).values():
                (await client.get(path, params=params)).raise_for_status()
    levels = [await run_level(users) for users in LEVELS]
    write_results(
        "statistics",
        {"seconds_per_level": SECONDS, "timeout_seconds": TIMEOUT_SECONDS, "levels": levels},
    )


if __name__ == "__main__":
    asyncio.run(main())
