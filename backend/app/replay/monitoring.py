"""In-process replay health: open streams, frame latency and error rates.

The API runs as one uvicorn process on one instance, so counters held here see
all replay traffic. They reset when the process restarts. Session counts by
state come from the database instead (see ``count_replay_sessions``), so they
survive restarts.

Health is judged over a sliding window (``WINDOW``):

- **Error rate:** server-side failures (5xx responses on replay endpoints and
  streams that end with an unexpected error) divided by replay operations
  (requests plus streams opened). Client errors (4xx) are reported but not
  counted: a 404 after expiry and a rejected seek are normal.
- **Frame latency:** time from the start of a stream tick (advance the session,
  fetch its reports, serialize) to the frame being sent. A tick runs every
  second, so a p95 near one second means playback is falling behind.

When either crosses its threshold the status becomes ``unhealthy`` and a
``replay_health_degraded`` warning is logged once; ``replay_health_recovered``
is logged when it clears. Documented in
``backend/docs/architecture/Replay_Monitoring.md``.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from app.health import HealthStatus
from app.logging.logger import get_logger

logger = get_logger(__name__)

WINDOW_SECONDS = 15 * 60
# Server-side failures as a fraction of operations, once there are enough to judge.
ERROR_RATE_THRESHOLD = 0.05
MIN_OPERATIONS_FOR_ERROR_RATE = 20
# p95 frame latency; the stream ticks once a second.
FRAME_LATENCY_P95_THRESHOLD_MS = 750.0
MIN_FRAMES_FOR_LATENCY = 20
# Bounds memory however busy replay gets; percentiles use the newest frames.
MAX_FRAME_SAMPLES = 10_000
# How often recording paths re-evaluate health for alerting.
ALERT_CHECK_INTERVAL_SECONDS = 30.0


def percentile(values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile; None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(math.ceil(fraction * len(ordered)), 1)
    return ordered[rank - 1]


@dataclass(frozen=True)
class FrameStats:
    count: int
    observations: int
    p50_ms: float | None
    p95_ms: float | None
    max_ms: float | None


@dataclass(frozen=True)
class ErrorStats:
    requests: int
    streams_opened: int
    client_errors: int
    server_errors: int
    stream_errors: int
    error_rate: float | None


@dataclass(frozen=True)
class ReplayHealthSnapshot:
    status: HealthStatus
    reasons: list[str]
    window_seconds: int
    open_streams: int
    frames: FrameStats
    errors: ErrorStats


@dataclass
class ReplayMonitor:
    clock: Callable[[], float] = time.monotonic
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _open_streams: int = 0
    # (time, latency_ms, observation_count)
    _frames: deque[tuple[float, float, int]] = field(
        default_factory=lambda: deque(maxlen=MAX_FRAME_SAMPLES)
    )
    # (time, kind) with kind in request, client_error, server_error, stream_opened, stream_error
    _events: deque[tuple[float, str]] = field(default_factory=deque)
    _unhealthy: bool = False
    _last_alert_check: float = float("-inf")

    # Recording -----------------------------------------------------------

    def stream_opened(self) -> None:
        with self._lock:
            self._open_streams += 1
            self._events.append((self.clock(), "stream_opened"))
        self._maybe_alert()

    def stream_closed(self, *, error: bool = False) -> None:
        with self._lock:
            self._open_streams = max(self._open_streams - 1, 0)
            if error:
                self._events.append((self.clock(), "stream_error"))
        self._maybe_alert()

    def record_frame(self, latency_seconds: float, observation_count: int) -> None:
        with self._lock:
            self._frames.append((self.clock(), latency_seconds * 1000, observation_count))
        self._maybe_alert()

    def record_request(self, status_code: int) -> None:
        now = self.clock()
        with self._lock:
            self._events.append((now, "request"))
            if 400 <= status_code < 500:
                self._events.append((now, "client_error"))
            elif status_code >= 500:
                self._events.append((now, "server_error"))
        self._maybe_alert()

    # Reading -------------------------------------------------------------

    def snapshot(self) -> ReplayHealthSnapshot:
        now = self.clock()
        cutoff = now - WINDOW_SECONDS
        with self._lock:
            while self._events and self._events[0][0] < cutoff:
                self._events.popleft()
            while self._frames and self._frames[0][0] < cutoff:
                self._frames.popleft()
            kinds = [kind for _, kind in self._events]
            latencies = [latency for _, latency, _ in self._frames]
            observations = sum(count for _, _, count in self._frames)
            open_streams = self._open_streams

        counts = {kind: kinds.count(kind) for kind in set(kinds)}
        requests = counts.get("request", 0)
        streams_opened = counts.get("stream_opened", 0)
        server_errors = counts.get("server_error", 0)
        stream_errors = counts.get("stream_error", 0)
        operations = requests + streams_opened
        error_rate = (server_errors + stream_errors) / operations if operations else None

        frames = FrameStats(
            count=len(latencies),
            observations=observations,
            p50_ms=_round(percentile(latencies, 0.5)),
            p95_ms=_round(percentile(latencies, 0.95)),
            max_ms=_round(max(latencies) if latencies else None),
        )
        errors = ErrorStats(
            requests=requests,
            streams_opened=streams_opened,
            client_errors=counts.get("client_error", 0),
            server_errors=server_errors,
            stream_errors=stream_errors,
            error_rate=None if error_rate is None else round(error_rate, 4),
        )

        reasons: list[str] = []
        if (
            error_rate is not None
            and operations >= MIN_OPERATIONS_FOR_ERROR_RATE
            and error_rate >= ERROR_RATE_THRESHOLD
        ):
            reasons.append(
                f"error rate {error_rate:.1%} over {operations} operations "
                f"(threshold {ERROR_RATE_THRESHOLD:.0%})"
            )
        if (
            frames.p95_ms is not None
            and frames.count >= MIN_FRAMES_FOR_LATENCY
            and frames.p95_ms >= FRAME_LATENCY_P95_THRESHOLD_MS
        ):
            reasons.append(
                f"frame latency p95 {frames.p95_ms:.0f} ms "
                f"(threshold {FRAME_LATENCY_P95_THRESHOLD_MS:.0f} ms)"
            )

        return ReplayHealthSnapshot(
            status=HealthStatus.UNHEALTHY if reasons else HealthStatus.HEALTHY,
            reasons=reasons,
            window_seconds=WINDOW_SECONDS,
            open_streams=open_streams,
            frames=frames,
            errors=errors,
        )

    def check_and_alert(self) -> ReplayHealthSnapshot:
        """Snapshot, logging a warning when health degrades and info when it recovers."""
        snapshot = self.snapshot()
        unhealthy = snapshot.status is HealthStatus.UNHEALTHY
        with self._lock:
            changed = unhealthy != self._unhealthy
            self._unhealthy = unhealthy
            self._last_alert_check = self.clock()
        if changed:
            extra = {
                "operation": "replay_monitoring",
                "event": "replay_health_degraded" if unhealthy else "replay_health_recovered",
                "reasons": snapshot.reasons,
                "open_streams": snapshot.open_streams,
                "error_rate": snapshot.errors.error_rate,
                "server_errors": snapshot.errors.server_errors,
                "stream_errors": snapshot.errors.stream_errors,
                "frame_latency_p95_ms": snapshot.frames.p95_ms,
                "window_seconds": snapshot.window_seconds,
            }
            if unhealthy:
                logger.warning(
                    "Replay health degraded: " + "; ".join(snapshot.reasons), extra=extra
                )
            else:
                logger.info("Replay health recovered", extra=extra)
        return snapshot

    def _maybe_alert(self) -> None:
        with self._lock:
            due = self.clock() - self._last_alert_check >= ALERT_CHECK_INTERVAL_SECONDS
        if due:
            self.check_and_alert()

    def reset(self) -> None:
        """For tests: forget everything recorded."""
        with self._lock:
            self._open_streams = 0
            self._frames.clear()
            self._events.clear()
            self._unhealthy = False
            self._last_alert_check = float("-inf")


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


replay_monitor = ReplayMonitor()
