import os
from collections.abc import Iterator
from unittest.mock import patch

import pytest

from app.ai.guard.usage import MemoryUsageRecorder
from app.logging.jobs import reset_failure_counts
from app.replay.monitoring import replay_monitor


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip ``live`` tests unless RADIO_ATLAS_LIVE_TESTS=1.

    They call NOAA and PSK Reporter, so an outage there would fail unrelated
    CI runs (#111). Parsing is covered by unit tests with recorded responses.
    """

    if os.environ.get("RADIO_ATLAS_LIVE_TESTS") == "1":
        return
    skip = pytest.mark.skip(reason="live service test; set RADIO_ATLAS_LIVE_TESTS=1 to run")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def _independent_job_failure_counts() -> Iterator[None]:
    """Job failure counts are process-wide; keep them from leaking between tests."""
    reset_failure_counts()
    yield
    reset_failure_counts()


@pytest.fixture(autouse=True)
def _independent_replay_monitor() -> Iterator[None]:
    """The replay monitor is process-wide; start each test from zero."""
    replay_monitor.reset()
    yield
    replay_monitor.reset()


@pytest.fixture(autouse=True)
def _memory_ai_usage() -> Iterator[MemoryUsageRecorder]:
    """AI usage is counted per process; count it in memory, per test.

    Tests that check the database recorder build their own.
    """
    recorder = MemoryUsageRecorder()
    with patch("app.ai.guard.factory._usage", recorder):
        yield recorder
