"""Per-visitor rate limits and the limit on regenerating one story (ADR-011).

Counted in memory: the API runs as one instance (render.yaml), and a restart
forgetting the counts is acceptable because the daily budget, which is
stored, is the hard cap. Visitor keys are opaque; the API layer decides what
identifies a visitor and should hash it.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class RateLimits:
    visitor_calls: int = 10
    visitor_window_seconds: float = 3600.0
    regenerations: int = 3
    regeneration_window_seconds: float = 86400.0


class SlidingWindow:
    """At most ``limit`` events per key in any ``window_seconds``."""

    def __init__(
        self,
        limit: int,
        window_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = 50_000,
    ) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._clock = clock
        self._max_keys = max_keys
        self._events: dict[str, deque[float]] = {}

    def retry_after(self, key: str) -> float | None:
        """Seconds until ``key`` may act again, or ``None`` if it may now."""

        events = self._current(key)
        if len(events) < self.limit:
            return None
        return max(events[0] + self.window_seconds - self._clock(), 0.0)

    def record(self, key: str) -> None:
        if key not in self._events and len(self._events) >= self._max_keys:
            self._prune()
        self._events.setdefault(key, deque()).append(self._clock())

    def _current(self, key: str) -> deque[float]:
        events = self._events.get(key, deque())
        cutoff = self._clock() - self.window_seconds
        while events and events[0] <= cutoff:
            events.popleft()
        if not events:
            self._events.pop(key, None)
        return events

    def _prune(self) -> None:
        for key in list(self._events):
            self._current(key)
        # Still full: drop the keys idle longest. Errs toward allowing calls.
        while len(self._events) >= self._max_keys:
            oldest = min(self._events, key=lambda key: self._events[key][-1])
            del self._events[oldest]


class RateLimiter:
    def __init__(self, limits: RateLimits, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.visitors = SlidingWindow(
            limits.visitor_calls, limits.visitor_window_seconds, clock=clock
        )
        self.regenerations = SlidingWindow(
            limits.regenerations, limits.regeneration_window_seconds, clock=clock
        )

    def check(self, visitor: str, regeneration_of: str | None) -> tuple[str, float] | None:
        """Which limit blocks this call and for how long, or ``None``."""

        wait = self.visitors.retry_after(visitor)
        if wait is not None:
            return "visitor", wait
        if regeneration_of is not None:
            wait = self.regenerations.retry_after(regeneration_of)
            if wait is not None:
                return "regeneration", wait
        return None

    def record(self, visitor: str, regeneration_of: str | None) -> None:
        self.visitors.record(visitor)
        if regeneration_of is not None:
            self.regenerations.record(regeneration_of)
