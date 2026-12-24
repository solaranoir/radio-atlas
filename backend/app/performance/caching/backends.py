"""Bounded in-memory LRU+TTL and opt-in Redis cache backends (Phase 5 Story 5.3).

On Render's single-instance API plan, ``MemoryTTLCache`` delivers sub-millisecond
response caching with zero extra managed-Redis spend (see issue #116 / #216).
When scaling to multiple API replicas, set ``RADIO_ATLAS_REDIS_URL`` to activate
``RedisCacheBackend`` behind the exact same ``CacheBackend`` protocol.
"""

from __future__ import annotations

import importlib
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Protocol

from app.logging.logger import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class CacheStats:
    """Point-in-time counters for hit-rate benchmarking and diagnostics."""

    hits: int = 0
    misses: int = 0
    sets: int = 0
    evictions: int = 0
    invalidations: int = 0
    errors: int = 0
    size: int = 0

    @property
    def hit_rate(self) -> float:
        lookups = self.hits + self.misses
        return round(self.hits / lookups, 4) if lookups else 0.0


class CacheBackend(Protocol):
    """Provider-independent byte cache interface."""

    def get(self, key: str) -> bytes | None: ...

    def set(self, key: str, value: bytes, *, ttl_seconds: int) -> None: ...

    def delete(self, key: str) -> None: ...

    def clear(self) -> None: ...

    def stats(self) -> CacheStats: ...


class MemoryTTLCache:
    """Thread-safe bounded LRU cache with monotonic per-entry TTL expiration."""

    def __init__(
        self,
        *,
        max_entries: int = 1024,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be positive")
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, tuple[float, bytes]] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._sets = 0
        self._evictions = 0
        self._invalidations = 0

    def get(self, key: str) -> bytes | None:
        now = self._clock()
        with self._lock:
            item = self._entries.get(key)
            if item is None:
                self._misses += 1
                return None
            expires_at, payload = item
            if now >= expires_at:
                del self._entries[key]
                self._evictions += 1
                self._misses += 1
                return None
            self._entries.move_to_end(key)
            self._hits += 1
            return payload

    def set(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        expires_at = self._clock() + ttl_seconds
        with self._lock:
            self._entries[key] = (expires_at, value)
            self._entries.move_to_end(key)
            self._sets += 1
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
                self._evictions += 1

    def delete(self, key: str) -> None:
        with self._lock:
            if key in self._entries:
                del self._entries[key]
                self._invalidations += 1

    def clear(self) -> None:
        with self._lock:
            removed = len(self._entries)
            self._entries.clear()
            self._invalidations += removed

    def stats(self) -> CacheStats:
        with self._lock:
            return CacheStats(
                hits=self._hits,
                misses=self._misses,
                sets=self._sets,
                evictions=self._evictions,
                invalidations=self._invalidations,
                errors=0,
                size=len(self._entries),
            )


class RedisClientProtocol(Protocol):
    """Minimal subset of ``redis.Redis`` used by ``RedisCacheBackend``."""

    def get(self, name: str) -> bytes | str | None: ...

    def setex(self, name: str, time: int, value: bytes) -> object: ...

    def delete(self, *names: str) -> object: ...

    def scan_iter(
        self, match: str | None = None, count: int | None = None
    ) -> Iterable[bytes | str]: ...


class RedisCacheBackend:
    """Fail-open Redis cache backend for multi-replica deployments.

    Any Redis transport or timeout error is logged once per operation and
    treated as a cache miss so API traffic degrades gracefully to PostgreSQL.
    """

    def __init__(
        self,
        client: RedisClientProtocol,
        *,
        key_prefix: str = "radio_atlas:cache:",
    ) -> None:
        self._client = client
        self._prefix = key_prefix
        self._lock = threading.Lock()
        self._hits = 0
        self._misses = 0
        self._sets = 0
        self._invalidations = 0
        self._errors = 0

    @classmethod
    def from_url(
        cls,
        redis_url: str,
        *,
        socket_timeout: float = 0.5,
        key_prefix: str = "radio_atlas:cache:",
    ) -> RedisCacheBackend:
        redis_mod = importlib.import_module("redis")
        client: RedisClientProtocol = redis_mod.Redis.from_url(
            redis_url,
            socket_connect_timeout=socket_timeout,
            socket_timeout=socket_timeout,
            decode_responses=False,
        )
        return cls(client, key_prefix=key_prefix)

    def _full_key(self, key: str) -> str:
        return f"{self._prefix}{key}"

    def get(self, key: str) -> bytes | None:
        try:
            raw = self._client.get(self._full_key(key))
        except Exception:
            with self._lock:
                self._errors += 1
                self._misses += 1
            logger.warning(
                "Redis cache GET failed; falling through to origin",
                extra={"operation": "cache", "backend": "redis"},
            )
            return None

        if raw is None:
            with self._lock:
                self._misses += 1
            return None

        payload = raw.encode("utf-8") if isinstance(raw, str) else bytes(raw)
        with self._lock:
            self._hits += 1
        return payload

    def set(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            return
        try:
            self._client.setex(self._full_key(key), ttl_seconds, value)
            with self._lock:
                self._sets += 1
        except Exception:
            with self._lock:
                self._errors += 1
            logger.warning(
                "Redis cache SET failed; continuing without caching",
                extra={"operation": "cache", "backend": "redis"},
            )

    def delete(self, key: str) -> None:
        try:
            self._client.delete(self._full_key(key))
            with self._lock:
                self._invalidations += 1
        except Exception:
            with self._lock:
                self._errors += 1

    def clear(self) -> None:
        try:
            keys = [
                k.decode("utf-8") if isinstance(k, bytes) else k
                for k in self._client.scan_iter(match=f"{self._prefix}*", count=200)
            ]
            if keys:
                self._client.delete(*keys)
                with self._lock:
                    self._invalidations += len(keys)
        except Exception:
            with self._lock:
                self._errors += 1

    def stats(self) -> CacheStats:
        with self._lock:
            return CacheStats(
                hits=self._hits,
                misses=self._misses,
                sets=self._sets,
                evictions=0,
                invalidations=self._invalidations,
                errors=self._errors,
                size=0,
            )
