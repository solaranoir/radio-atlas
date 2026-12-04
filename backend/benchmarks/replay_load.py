"""Concurrent replay sessions streaming the seeded peak hour, at Render's limits.

Each session is created over the seeded day, seeks to 14:00 UTC (the busiest
hour), plays at the given speed and reads frames for ``LOADTEST_REPLAY_SECONDS``.
The stream ticks every second, so a healthy session receives about one frame a
second; longer gaps mean the server can't keep up. Levels are
``speed x sessions`` pairs in ``LOADTEST_REPLAY_LEVELS``. The frontend offers
speeds 1, 60 and 3600.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import timedelta
from typing import Any

import httpx
from websockets.asyncio.client import connect

from benchmarks.common import API_URL, DAY, DAY_END, env_int, percentile, summarize, write_results

LEVELS = [
    (float(speed), int(sessions))
    for speed, sessions in (
        level.split("x")
        for level in os.environ.get("LOADTEST_REPLAY_LEVELS", "60x1,60x5,60x10,1x10,3600x1").split(
            ","
        )
    )
]
SECONDS = env_int("LOADTEST_REPLAY_SECONDS", 30)
PEAK = DAY + timedelta(hours=14)
SESSIONS = f"{API_URL}/api/v1/replay/sessions"
WS_BASE = API_URL.replace("http://", "ws://").replace("https://", "wss://")


async def run_session(client: httpx.AsyncClient, speed: float) -> dict[str, Any]:
    result: dict[str, Any] = {"frames": [], "error": None}
    try:
        created = await client.post(
            SESSIONS, json={"start_time": DAY.isoformat(), "end_time": DAY_END.isoformat()}
        )
        created.raise_for_status()
        session_id = created.json()["session_id"]
        path = f"{SESSIONS}/{session_id}"
        for action in (
            {"action": "speed", "speed": speed},
            {"action": "seek", "position": PEAK.isoformat()},
            {"action": "play"},
        ):
            (await client.patch(path, json=action)).raise_for_status()
        url = f"{WS_BASE}/api/v1/replay/sessions/{session_id}/stream"
        async with connect(url, max_size=None, open_timeout=60, close_timeout=5) as socket:
            await socket.recv()  # session message
            deadline = time.monotonic() + SECONDS
            # Allow one late frame after the deadline so slow ticks are measured, not cut off.
            while (remaining := deadline - time.monotonic()) > 0 or not result["frames"]:
                try:
                    message = await asyncio.wait_for(socket.recv(), timeout=max(remaining, 0) + 60)
                except TimeoutError:
                    result["error"] = "no frame within 60 s after the deadline"
                    break
                received = time.monotonic()
                frame = json.loads(message)
                result["frames"].append((received, len(message), len(frame["observations"])))
                if frame.get("state") == "completed":
                    break  # Reached the end of the day: no more frames follow.
        # Close while playing, then pause: the server notices a closed socket only
        # when it next sends, and sends only while playing. Pausing first would
        # leave its stream loop polling forever (see the baselines doc).
        await asyncio.sleep(2)
        await client.patch(path, json={"action": "pause"})
    except Exception as error:
        result["error"] = f"{type(error).__name__}: {error}"
    return result


async def run_level(speed: float, sessions: int) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=120) as client:
        started = time.monotonic()
        runs = await asyncio.gather(*(run_session(client, speed) for _ in range(sessions)))
        elapsed = time.monotonic() - started
    intervals: list[float] = []
    sizes: list[int] = []
    reports: list[int] = []
    for run in runs:
        times = [frame[0] for frame in run["frames"]]
        intervals += [later - earlier for earlier, later in zip(times, times[1:], strict=False)]
        sizes += [frame[1] for frame in run["frames"]]
        reports += [frame[2] for frame in run["frames"]]
    frames = len(sizes)
    errors = [run["error"] for run in runs if run["error"]]
    interval = summarize(intervals)
    result = {
        "speed": speed,
        "sessions": sessions,
        "seconds": round(elapsed, 1),
        "frames": frames,
        "frames_per_session_per_second": round(frames / sessions / SECONDS, 2),
        "frame_interval": interval,
        "frame_bytes_p50": percentile([float(s) for s in sizes], 0.5),
        "frame_bytes_max": max(sizes) if sizes else None,
        "reports_per_frame_mean": round(sum(reports) / frames) if frames else None,
        "throughput_mb_per_second": round(sum(sizes) / elapsed / 1e6, 2),
        "errors": errors,
    }
    print(
        f"{speed:g}x x{sessions}: {frames} frames, interval p95 "
        f"{interval['p95_ms']} ms, {len(errors)} errors",
        flush=True,
    )
    return result


async def main() -> None:
    levels = [await run_level(speed, sessions) for speed, sessions in LEVELS]
    health: object
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            health = (await client.get(f"{API_URL}/health/replay")).json()
    except httpx.HTTPError as error:
        health = f"unavailable: {type(error).__name__}: {error}"
    write_results(
        "replay",
        {
            "seconds_per_level": SECONDS,
            "position": PEAK.isoformat(),
            "levels": levels,
            "health_after": health,
        },
    )


if __name__ == "__main__":
    asyncio.run(main())
