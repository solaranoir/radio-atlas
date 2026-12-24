"""Response cache manager with O(1) namespace invalidation and Prometheus metrics."""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.config import Settings
from app.logging.logger import get_logger
from app.observability.metrics import record_cache_operation
from app.performance.caching.backends import (
    CacheBackend,
    CacheStats,
    MemoryTTLCache,
    RedisCacheBackend,
)

logger = get_logger(__name__)


@dataclass(frozen=True)
class CachePolicy:
    """Declarative caching rule for a read-only API path."""

    namespace: str
    ttl_seconds: int


@dataclass(frozen=True)
class CachedResponse:
    """Serialized HTTP 200 payload stored in the response cache."""

    status_code: int
    media_type: str
    body: bytes


def canonical_cache_key(
    *,
    namespace: str,
    epoch: int,
    path: str,
    query_items: Sequence[tuple[str, str]],
) -> str:
    """Build a deterministic key independent of query parameter order."""

    sorted_params = sorted((k, v) for k, v in query_items)
    raw = json.dumps([path, sorted_params], separators=(",", ":"))
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"v{epoch}:{namespace}:{digest}"


class ResponseCacheManager:
    """Manages per-route response caching, O(1) namespace invalidation, and metrics."""

    def __init__(
        self,
        backend: CacheBackend,
        policies: Mapping[str, CachePolicy],
        *,
        enabled: bool = True,
        backend_name: str = "memory",
    ) -> None:
        self._backend = backend
        self._policies = dict(policies)
        self._enabled = enabled
        self.backend_name = backend_name
        self._epochs: dict[str, int] = {}
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self._enabled

    def policy_for(self, path: str) -> CachePolicy | None:
        if not self._enabled:
            return None
        return self._policies.get(path)

    def _epoch_for(self, namespace: str) -> int:
        with self._lock:
            return self._epochs.get(namespace, 1)

    def get(
        self,
        *,
        policy: CachePolicy,
        path: str,
        query_items: Sequence[tuple[str, str]],
    ) -> CachedResponse | None:
        key = canonical_cache_key(
            namespace=policy.namespace,
            epoch=self._epoch_for(policy.namespace),
            path=path,
            query_items=query_items,
        )
        raw = self._backend.get(key)
        if raw is None:
            record_cache_operation(policy.namespace, "miss")
            return None
        try:
            header_len_end = raw.index(b"\n")
            meta = json.loads(raw[:header_len_end].decode("utf-8"))
            body = raw[header_len_end + 1 :]
            record_cache_operation(policy.namespace, "hit")
            return CachedResponse(
                status_code=int(meta["status_code"]),
                media_type=str(meta["media_type"]),
                body=body,
            )
        except Exception:
            record_cache_operation(policy.namespace, "error")
            self._backend.delete(key)
            return None

    def put(
        self,
        *,
        policy: CachePolicy,
        path: str,
        query_items: Sequence[tuple[str, str]],
        response: CachedResponse,
    ) -> None:
        key = canonical_cache_key(
            namespace=policy.namespace,
            epoch=self._epoch_for(policy.namespace),
            path=path,
            query_items=query_items,
        )
        header = json.dumps(
            {"status_code": response.status_code, "media_type": response.media_type},
            separators=(",", ":"),
        ).encode("utf-8")
        self._backend.set(key, header + b"\n" + response.body, ttl_seconds=policy.ttl_seconds)

    def invalidate_namespace(self, namespace: str) -> int:
        """O(1) logical invalidation of all keys in ``namespace`` by bumping its epoch."""

        with self._lock:
            next_epoch = self._epochs.get(namespace, 1) + 1
            self._epochs[namespace] = next_epoch
        record_cache_operation(namespace, "invalidate")
        return next_epoch

    def clear(self) -> None:
        with self._lock:
            self._epochs.clear()
        self._backend.clear()

    def stats(self) -> CacheStats:
        return self._backend.stats()


def default_cache_policies(settings: Settings) -> dict[str, CachePolicy]:
    """Read-heavy, rollup-backed endpoints selected from Story 5.1 profiling."""

    stats_policy = CachePolicy(
        namespace="statistics",
        ttl_seconds=settings.radio_atlas_cache_ttl_statistics_seconds,
    )
    solar_policy = CachePolicy(
        namespace="solar_conditions",
        ttl_seconds=settings.radio_atlas_cache_ttl_solar_seconds,
    )
    timeline_policy = CachePolicy(
        namespace="timeline",
        ttl_seconds=settings.radio_atlas_cache_ttl_timeline_seconds,
    )
    return {
        "/api/v1/statistics/bands": stats_policy,
        "/api/v1/statistics/stations": stats_policy,
        "/api/v1/statistics/solar-correlation": stats_policy,
        "/api/v1/solar-conditions": solar_policy,
        "/api/v1/timeline": timeline_policy,
    }


def build_response_cache(settings: Settings) -> ResponseCacheManager:
    """Build the configured response cache (MemoryTTLCache default; opt-in Redis)."""

    policies = default_cache_policies(settings)
    if not settings.radio_atlas_response_cache_enabled:
        return ResponseCacheManager(
            MemoryTTLCache(max_entries=16),
            policies,
            enabled=False,
            backend_name="disabled",
        )

    backend: CacheBackend
    backend_name = "memory"
    if settings.radio_atlas_redis_url:
        try:
            backend = RedisCacheBackend.from_url(settings.radio_atlas_redis_url)
            backend_name = "redis"
        except Exception:
            logger.warning(
                "Could not initialize Redis cache backend; falling back to in-memory LRU+TTL",
                extra={"operation": "cache"},
                exc_info=True,
            )
            backend = MemoryTTLCache(max_entries=settings.radio_atlas_response_cache_max_entries)
    else:
        backend = MemoryTTLCache(max_entries=settings.radio_atlas_response_cache_max_entries)

    return ResponseCacheManager(
        backend,
        policies,
        enabled=True,
        backend_name=backend_name,
    )
