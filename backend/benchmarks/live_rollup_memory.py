"""Memory and CPU of the worker's in-memory hourly rollups at peak volume (#110).

No database: spots are generated in 100-spot batches, as the ingestion worker
stores them, and counted into one ``HourAccumulator``. Reports the process's
resident memory before, after counting, and while building the rows to write.

- ``seeded``: the load-test seed's peak hour (952,467 spots, 20,000 senders and
  4,000 receivers drawn with the same skew).
- ``wide``: the same volume over 3x the callsigns with less skew, for many
  more distinct sender-receiver pairs than production shows.

Run in the backend image (Linux, for /proc):
    python -m benchmarks.live_rollup_memory
"""

from __future__ import annotations

import gc
import os
import random
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from app.analytics.aggregation.live import HourAccumulator
from app.domain import SpotObservation
from benchmarks.common import env_int, write_results

HOUR = datetime(2026, 11, 29, 14, tzinfo=UTC)
PEAK_SPOTS = env_int("LIVE_ROLLUP_SPOTS", 952_467)
BATCH = 100
SCENARIOS = {
    # senders, receivers, sender skew, receiver skew (as in benchmarks/seed.py)
    "seeded": (20_000, 4_000, 2, 3),
    "wide": (60_000, 12_000, 1.5, 2),
}
BANDS = ["20m"] * 55 + ["15m"] * 15 + ["17m"] * 12 + ["10m"] * 12 + ["12m"] * 6
MODES = ["FT8"] * 80 + ["FT4"] * 15 + ["CW"] * 5


def rss_mb() -> float:
    with open("/proc/self/statm") as statm:
        pages = int(statm.read().split()[1])
    return round(pages * os.sysconf("SC_PAGE_SIZE") / 2**20, 1)


def batch(rng: random.Random, start: int, scenario: tuple[int, int, float, float]) -> list[Any]:
    senders, receivers, sender_skew, receiver_skew = scenario
    step = 3600 / PEAK_SPOTS
    return [
        SpotObservation(
            provider="psk_reporter",
            observed_at=HOUR + timedelta(seconds=(start + offset) * step),
            sender_callsign=f"S{int(senders * rng.random() ** sender_skew):05d}",
            receiver_callsign=f"R{int(receivers * rng.random() ** receiver_skew):05d}",
            band=rng.choice(BANDS),
            mode=rng.choice(MODES),
            snr_db=None if rng.random() < 0.1 else rng.randint(-24, 10),
        )
        for offset in range(min(BATCH, PEAK_SPOTS - start))
    ]


def run(name: str) -> dict[str, Any]:
    gc.collect()
    rng = random.Random(110)
    before = rss_mb()
    hour = HourAccumulator(HOUR, complete=True)
    counting = 0.0
    for start in range(0, PEAK_SPOTS, BATCH):
        spots = batch(rng, start, SCENARIOS[name])
        started = time.perf_counter()
        for spot in spots:
            hour.add(spot)
        counting += time.perf_counter() - started
    gc.collect()
    counted = rss_mb()

    started = time.perf_counter()
    band_rows = hour.band_rows()
    station_rows = hour.station_rows()
    building = time.perf_counter() - started
    with_rows = rss_mb()
    result = {
        "spots": hour.observation_count,
        "distinct_pairs": len(hour._pairs),
        "callsigns": len(hour._callsigns),
        "band_rows": len(band_rows),
        "station_rows": sum(len(rows) for rows in station_rows.values()),
        "rss_before_mb": before,
        "accumulator_mb": round(counted - before, 1),
        "rows_mb": round(with_rows - counted, 1),
        "count_us_per_spot": round(counting / hour.observation_count * 1e6, 2),
        "build_rows_seconds": round(building, 2),
    }
    del band_rows, station_rows, hour
    gc.collect()
    return result


def main() -> None:
    write_results(
        "live_rollups",
        {
            "basis": (
                "one peak hour counted in memory, Python 3.12 backend image; "
                "worker plan 0.5 CPU / 512 MB"
            ),
            **{name: run(name) for name in SCENARIOS},
        },
    )


if __name__ == "__main__":
    main()
