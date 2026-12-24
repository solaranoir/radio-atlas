"""Unit tests for Story 5.3 caching backends, invalidation, middleware, and hit rates."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from app.analytics.statistics.metrics import BandActivityMetrics, SignalQualityMetrics
from app.analytics.statistics.service import BandRollup, BandStatistics
from app.api.dependencies import get_statistics_service
from app.main import create_app
from app.performance.caching.backends import MemoryTTLCache, RedisCacheBackend
from app.performance.caching.manager import (
    CachedResponse,
    CachePolicy,
    ResponseCacheManager,
    canonical_cache_key,
)


class _FakeRedisClient:
    def __init__(self, *, fail: bool = False) -> None:
        self.store: dict[str, bytes] = {}
        self.ttls: dict[str, int] = {}
        self.fail = fail

    def get(self, name: str) -> bytes | None:
        if self.fail:
            raise ConnectionError("redis down")
        return self.store.get(name)

    def setex(self, name: str, time: int, value: bytes) -> bool:
        if self.fail:
            raise ConnectionError("redis down")
        self.store[name] = value
        self.ttls[name] = time
        return True

    def delete(self, *names: str) -> int:
        if self.fail:
            raise ConnectionError("redis down")
        removed = 0
        for name in names:
            if name in self.store:
                del self.store[name]
                removed += 1
        return removed

    def scan_iter(
        self, match: str | None = None, count: int | None = None
    ) -> Iterable[bytes | str]:
        if self.fail:
            raise ConnectionError("redis down")
        prefix = (match or "").rstrip("*")
        return [key for key in list(self.store) if key.startswith(prefix)]


def test_memory_ttl_cache_lru_eviction_and_expiration() -> None:
    now = 100.0
    cache = MemoryTTLCache(max_entries=2, clock=lambda: now)

    cache.set("a", b"1", ttl_seconds=10)
    cache.set("b", b"2", ttl_seconds=10)
    assert cache.get("a") == b"1"  # promotes 'a' so 'b' is least recently used
    cache.set("c", b"3", ttl_seconds=10)  # evicts 'b'

    assert cache.get("b") is None
    assert cache.get("a") == b"1"
    assert cache.get("c") == b"3"

    now = 111.0
    assert cache.get("a") is None
    stats = cache.stats()
    assert stats.hits == 3
    assert stats.evictions >= 2


def test_redis_cache_backend_roundtrip_and_fail_open_resilience() -> None:
    fake = _FakeRedisClient()
    backend = RedisCacheBackend(fake, key_prefix="test:")

    backend.set("k1", b"payload", ttl_seconds=60)
    assert backend.get("k1") == b"payload"
    assert fake.ttls["test:k1"] == 60

    backend.clear()
    assert backend.get("k1") is None

    # Outage must fail open without raising into API handlers.
    fake.fail = True
    backend.set("k2", b"payload", ttl_seconds=60)
    assert backend.get("k2") is None
    assert backend.stats().errors == 2


def test_namespace_invalidation_and_query_parameter_canonicalization() -> None:
    k1 = canonical_cache_key(
        namespace="statistics",
        epoch=1,
        path="/api/v1/statistics/bands",
        query_items=[("band", "20m"), ("resolution", "hour")],
    )
    k2 = canonical_cache_key(
        namespace="statistics",
        epoch=1,
        path="/api/v1/statistics/bands",
        query_items=[("resolution", "hour"), ("band", "20m")],
    )
    assert k1 == k2

    manager = ResponseCacheManager(
        MemoryTTLCache(),
        {"/api/v1/statistics/bands": CachePolicy(namespace="statistics", ttl_seconds=300)},
    )
    policy = manager.policy_for("/api/v1/statistics/bands")
    assert policy is not None
    manager.put(
        policy=policy,
        path="/api/v1/statistics/bands",
        query_items=[("band", "20m")],
        response=CachedResponse(200, "application/json", b"[]"),
    )
    assert manager.get(
        policy=policy, path="/api/v1/statistics/bands", query_items=[("band", "20m")]
    )

    # O(1) namespace invalidation makes previous entries unreachable immediately.
    new_epoch = manager.invalidate_namespace("statistics")
    assert new_epoch == 2
    assert (
        manager.get(policy=policy, path="/api/v1/statistics/bands", query_items=[("band", "20m")])
        is None
    )


def test_response_cache_middleware_serves_hits_and_bypasses_on_no_cache() -> None:
    class CountingStatsService:
        def __init__(self) -> None:
            self.calls = 0

        def get_band_statistics_series(
            self,
            **_kwargs: object,
        ) -> list[tuple[BandRollup, BandStatistics]]:
            self.calls += 1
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

    service = CountingStatsService()
    app = create_app()
    app.dependency_overrides[get_statistics_service] = lambda: service
    client = TestClient(app)

    params = {
        "start_time": "2026-12-24T00:00:00Z",
        "end_time": "2026-12-25T00:00:00Z",
        "resolution": "hour",
    }
    first = client.get("/api/v1/statistics/bands", params=params)
    second = client.get("/api/v1/statistics/bands", params=params)
    bypass = client.get(
        "/api/v1/statistics/bands",
        params=params,
        headers={"Cache-Control": "no-cache"},
    )

    assert first.status_code == 200
    assert first.headers["X-Cache"] == "MISS"
    assert second.status_code == 200
    assert second.headers["X-Cache"] == "HIT"
    assert second.json() == first.json()
    assert bypass.status_code == 200
    assert bypass.headers["X-Cache"] == "BYPASS"
    # Second request never touched the service; first and bypass did.
    assert service.calls == 2


def test_cache_hit_rate_benchmark_exceeds_target_under_dashboard_presets() -> None:
    """Simulate 500 dashboard requests across common 24h/7d/30d presets; assert >=90% hit rate."""

    manager = ResponseCacheManager(
        MemoryTTLCache(max_entries=256),
        {
            "/api/v1/statistics/bands": CachePolicy(namespace="statistics", ttl_seconds=300),
            "/api/v1/statistics/stations": CachePolicy(namespace="statistics", ttl_seconds=300),
            "/api/v1/statistics/solar-correlation": CachePolicy(
                namespace="statistics", ttl_seconds=300
            ),
        },
    )
    presets = [
        ("/api/v1/statistics/bands", [("preset", p), ("band", b)])
        for p in ("24h", "7d", "30d")
        for b in ("20m", "15m", "10m")
    ]
    for i in range(500):
        path, q = presets[i % len(presets)]
        policy = manager.policy_for(path)
        assert policy is not None
        if manager.get(policy=policy, path=path, query_items=q) is None:
            manager.put(
                policy=policy,
                path=path,
                query_items=q,
                response=CachedResponse(200, "application/json", b'{"ok":true}'),
            )

    stats = manager.stats()
    assert stats.hit_rate >= 0.95
