from unittest.mock import patch

import pytest

from app.health import HealthStatus
from app.replay.monitoring import (
    ALERT_CHECK_INTERVAL_SECONDS,
    WINDOW_SECONDS,
    ReplayMonitor,
    percentile,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def monitor(clock: FakeClock) -> ReplayMonitor:
    return ReplayMonitor(clock=clock)


def test_percentile_uses_nearest_rank() -> None:
    assert percentile([], 0.95) is None
    assert percentile([5.0], 0.95) == 5.0
    assert percentile([float(n) for n in range(1, 101)], 0.95) == 95.0
    assert percentile([3.0, 1.0, 2.0], 0.5) == 2.0


def test_no_traffic_is_healthy(monitor: ReplayMonitor) -> None:
    snapshot = monitor.snapshot()

    assert snapshot.status is HealthStatus.HEALTHY
    assert snapshot.reasons == []
    assert snapshot.open_streams == 0
    assert snapshot.frames.count == 0
    assert snapshot.frames.p95_ms is None
    assert snapshot.errors.error_rate is None


def test_open_streams_count_up_and_down_and_never_below_zero(monitor: ReplayMonitor) -> None:
    monitor.stream_opened()
    monitor.stream_opened()
    monitor.stream_closed()
    assert monitor.snapshot().open_streams == 1

    monitor.stream_closed()
    monitor.stream_closed()
    assert monitor.snapshot().open_streams == 0


def test_server_errors_over_threshold_make_replay_unhealthy(monitor: ReplayMonitor) -> None:
    for _ in range(19):
        monitor.record_request(200)
    monitor.record_request(500)

    snapshot = monitor.snapshot()

    assert snapshot.errors.requests == 20
    assert snapshot.errors.server_errors == 1
    assert snapshot.errors.error_rate == 0.05
    assert snapshot.status is HealthStatus.UNHEALTHY
    assert snapshot.reasons == ["error rate 5.0% over 20 operations (threshold 5%)"]


def test_too_few_operations_are_not_judged(monitor: ReplayMonitor) -> None:
    for _ in range(10):
        monitor.record_request(500)

    snapshot = monitor.snapshot()

    assert snapshot.errors.error_rate == 1.0
    assert snapshot.status is HealthStatus.HEALTHY


def test_client_errors_are_reported_but_not_counted_as_failures(monitor: ReplayMonitor) -> None:
    for status in [404] * 15 + [422] * 15:
        monitor.record_request(status)

    snapshot = monitor.snapshot()

    assert snapshot.errors.client_errors == 30
    assert snapshot.errors.error_rate == 0.0
    assert snapshot.status is HealthStatus.HEALTHY


def test_failed_streams_count_toward_the_error_rate(monitor: ReplayMonitor) -> None:
    for _ in range(18):
        monitor.record_request(200)
    monitor.stream_opened()
    monitor.stream_opened()
    monitor.stream_closed(error=True)
    monitor.stream_closed()

    errors = monitor.snapshot().errors

    assert (errors.streams_opened, errors.stream_errors) == (2, 1)
    assert errors.error_rate == 0.05


def test_slow_frames_make_replay_unhealthy(monitor: ReplayMonitor) -> None:
    for _ in range(18):
        monitor.record_frame(0.05, 10)
    monitor.record_frame(0.8, 500)
    monitor.record_frame(0.9, 500)

    snapshot = monitor.snapshot()

    assert snapshot.frames.count == 20
    assert snapshot.frames.observations == 1180
    assert snapshot.frames.p50_ms == 50.0
    assert snapshot.frames.p95_ms == 800.0
    assert snapshot.frames.max_ms == 900.0
    assert snapshot.reasons == ["frame latency p95 800 ms (threshold 750 ms)"]


def test_few_slow_frames_are_not_judged(monitor: ReplayMonitor) -> None:
    for _ in range(5):
        monitor.record_frame(2.0, 0)

    assert monitor.snapshot().status is HealthStatus.HEALTHY


def test_samples_older_than_the_window_are_dropped(
    monitor: ReplayMonitor, clock: FakeClock
) -> None:
    for _ in range(20):
        monitor.record_request(500)
        monitor.record_frame(2.0, 1)
    assert monitor.snapshot().status is HealthStatus.UNHEALTHY

    clock.now += WINDOW_SECONDS + 1
    snapshot = monitor.snapshot()

    assert snapshot.status is HealthStatus.HEALTHY
    assert snapshot.errors.requests == 0
    assert snapshot.frames.count == 0


def test_degradation_and_recovery_are_each_logged_once(
    monitor: ReplayMonitor, clock: FakeClock
) -> None:
    with patch("app.replay.monitoring.logger") as logger:
        for _ in range(20):
            monitor.record_request(500)
        monitor.check_and_alert()
        monitor.check_and_alert()

        assert logger.warning.call_count == 1
        degraded = logger.warning.call_args.kwargs["extra"]
        assert degraded["event"] == "replay_health_degraded"
        assert degraded["server_errors"] == 20

        clock.now += WINDOW_SECONDS + 1
        monitor.check_and_alert()
        monitor.check_and_alert()

        assert logger.info.call_count == 1
        assert logger.info.call_args.kwargs["extra"]["event"] == "replay_health_recovered"


def test_recording_checks_health_without_a_health_request(
    monitor: ReplayMonitor, clock: FakeClock
) -> None:
    with patch("app.replay.monitoring.logger") as logger:
        # The first recording checks at once; the alert fires on a later check.
        for _ in range(20):
            monitor.record_request(500)
        logger.warning.assert_not_called()

        clock.now += ALERT_CHECK_INTERVAL_SECONDS
        monitor.record_request(500)

        assert logger.warning.call_args.kwargs["extra"]["event"] == "replay_health_degraded"
