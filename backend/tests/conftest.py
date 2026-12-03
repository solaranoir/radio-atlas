from collections.abc import Iterator

import pytest

from app.logging.jobs import reset_failure_counts
from app.replay.monitoring import replay_monitor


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
