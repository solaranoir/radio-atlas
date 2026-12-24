"""Backend performance profiling script (Phase 5 Story 5.1, #214).

Profiles offline-reproducible API dispatch latency, ingestion/rollup hot paths,
session factory overhead, and ORM index definitions, outputting a JSON report.

Usage:
    cd backend
    RADIO_ATLAS_DATABASE_URL=postgresql+psycopg://radio_atlas:test@localhost:5432/test \\
      python -m scripts.profile_backend
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Any

from fastapi.testclient import TestClient

from app.analytics.aggregation.live import LiveRollups
from app.domain import SpotObservation
from app.infrastructure.database.base import Base
from app.infrastructure.database.session import create_session
from app.main import create_app
from app.observations.deduplication import observation_key
from app.performance.profiler import (
    audit_redundant_indexes,
    benchmark_callable,
    summarize_latencies,
)
from app.providers.noaa import NOAAProvider


def _profile_api_dispatch(iterations: int = 60) -> dict[str, Any]:
    client = TestClient(create_app())
    health = benchmark_callable(lambda: client.get("/health"), iterations=iterations)
    metrics = benchmark_callable(lambda: client.get("/metrics"), iterations=iterations)
    rum_payload = {"samples": [{"kind": "fps", "view": "globe", "value": 60.0}]}
    rum = benchmark_callable(
        lambda: client.post("/api/v1/observability/rum", json=rum_payload),
        iterations=iterations,
    )
    return {
        "GET /health": health.as_dict(),
        "GET /metrics": metrics.as_dict(),
        "POST /api/v1/observability/rum": rum.as_dict(),
    }


async def _profile_noaa_polling(simulated_rtt_ms: float = 60.0) -> dict[str, Any]:
    """Measure NOAAProvider.fetch() wall-clock time under uniform simulated network RTT."""

    class FakeHttpClient:
        async def get_json(self, url: str, **_kwargs: Any) -> Any:
            await asyncio.sleep(simulated_rtt_ms / 1000.0)
            if "f107_cm_flux" in url:
                return [
                    {
                        "time_tag": "2026-12-24T00:00:00Z",
                        "frequency": 2800,
                        "flux": 150.0,
                        "reporting_schedule": "Noon",
                        "ninety_day_mean": 145.0,
                    }
                ]
            if "planetary_k_index" in url:
                return [
                    {
                        "time_tag": "2026-12-24T00:00:00Z",
                        "kp_index": 2,
                        "estimated_kp": 2.33,
                        "kp": "2+",
                    }
                ]
            if "swpc_observed_ssn" in url:
                return [{"Obsdate": "2026-12-24T00:00:00Z", "swpc_ssn": 120.0}]
            if "ovation_aurora" in url:
                return {
                    "Observation Time": "2026-12-24T00:00:00Z",
                    "Forecast Time": "2026-12-24T00:30:00Z",
                    "coordinates": [[0, 65, 10]],
                }
            if "rtsw_mag_1m" in url:
                return [
                    {
                        "time_tag": "2026-12-24T00:00:00Z",
                        "bt": 4.2,
                        "bz_gsm": -2.1,
                        "overall_quality": 0,
                    }
                ]
            return [
                {
                    "time_tag": "2026-12-24T00:00:00Z",
                    "proton_speed": 410.0,
                    "proton_density": 5.5,
                    "proton_temperature": 85000.0,
                    "overall_quality": 0,
                }
            ]

        async def aclose(self) -> None:
            return None

    provider = NOAAProvider(http_client=FakeHttpClient())  # type: ignore[arg-type]
    samples: list[float] = []
    for _ in range(3):
        started = perf_counter()
        observations = await provider.fetch()
        samples.append((perf_counter() - started) * 1000.0)
    return {
        "simulated_feed_rtt_ms": simulated_rtt_ms,
        "feeds_count": 6,
        "observations_returned": len(observations),
        "fetch_latency": summarize_latencies(samples).as_dict(),
    }


def _profile_ingestion_and_live_rollups(spot_count: int = 5000) -> dict[str, Any]:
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

    return {
        "spot_count": spot_count,
        "unique_keys": len(set(keys)),
        "dedup_key_ms": round(dedup_ms, 2),
        "dedup_spots_per_sec": round(spot_count / max(dedup_ms / 1000.0, 1e-6), 1),
        "live_rollup_ms": round(rollup_ms, 2),
        "live_rollup_us_per_spot": round((rollup_ms * 1000.0) / spot_count, 2),
    }


def _profile_session_creation(iterations: int = 500) -> dict[str, Any]:
    def make_and_close() -> None:
        session = create_session()
        session.close()

    return benchmark_callable(make_and_close, iterations=iterations).as_dict()


def _audit_schema_indexes() -> list[dict[str, Any]]:
    # Ensure ORM models are imported and registered on Base.metadata.
    import app.infrastructure.database.models  # noqa: F401

    return [
        {
            "table": f.table,
            "redundant_index": f.redundant_index,
            "redundant_columns": list(f.redundant_columns),
            "covered_by": f.covered_by,
            "covering_columns": list(f.covering_columns),
        }
        for f in audit_redundant_indexes(Base.metadata)
    ]


async def run_profile() -> dict[str, Any]:
    return {
        "api_dispatch": _profile_api_dispatch(),
        "noaa_polling": await _profile_noaa_polling(),
        "ingestion_and_live_rollups": _profile_ingestion_and_live_rollups(),
        "session_creation": _profile_session_creation(),
        "redundant_indexes": _audit_schema_indexes(),
    }


def main() -> int:
    print(json.dumps(asyncio.run(run_profile()), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
