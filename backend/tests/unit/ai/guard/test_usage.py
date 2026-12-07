"""AI usage, spikes and budget warnings (Phase 4 Story 10.2)."""

import logging
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.ai.guard.budget import MemorySpendLedger
from app.ai.guard.guard import GuardPolicy
from app.ai.guard.usage import (
    SPIKE_FLOOR,
    MemoryUsageRecorder,
    Usage,
    UsageRecorder,
    is_spike,
    spikes,
)
from app.main import create_app
from tests.unit.ai.guard.test_guard import DAY, Harness, answer, unavailable

TODAY = date(2026, 12, 7)


def feature(day: date, requests: int, name: str = "qso_story") -> Usage:
    return Usage(day=day, kind="feature", name=name, requests=requests)


@pytest.mark.parametrize(
    ("today", "previous", "spike"),
    [
        (40, [], False),  # Under the floor, however quiet before.
        (SPIKE_FLOOR, [], True),  # No history: the floor alone.
        (60, [20] * 7, False),  # Three times the median is the line.
        (61, [20] * 7, True),
        (61, [20, 20, 20], True),  # Four missing days count as 0: the median is 0.
        (200, [100, 100, 100, 100, 0, 0, 0], False),
        (301, [100, 100, 100, 100, 0, 0, 0], True),
    ],
)
def test_is_spike(today: int, previous: list[int], spike: bool) -> None:
    assert is_spike(today, previous) is spike


def test_spikes_compares_each_name_with_its_own_history() -> None:
    rows = [feature(TODAY - timedelta(days=n), 20) for n in range(1, 8)]
    rows += [feature(TODAY, 61), feature(TODAY, 61, name="other")]

    assert spikes(rows, TODAY) == ["feature:other", "feature:qso_story"]
    assert spikes(rows[:-1], TODAY) == ["feature:qso_story"]


async def test_the_recorder_adds_up_and_alerts_once(caplog: pytest.LogCaptureFixture) -> None:
    recorder = MemoryUsageRecorder()

    for _ in range(SPIKE_FLOOR + 5):
        await recorder.record(Usage(TODAY, "feature", "qso_story", 1, 0, 100, 20, Decimal("0.001")))

    [row] = await recorder.between(TODAY, TODAY)
    assert (row.requests, row.input_tokens, row.output_tokens) == (55, 5500, 1100)
    assert row.cost_usd == Decimal("0.055")
    alerts = [r for r in caplog.records if getattr(r, "alert", None) == "usage_spike"]
    assert len(alerts) == 1
    assert alerts[0].levelno == logging.ERROR
    assert alerts[0].requests == SPIKE_FLOOR  # type: ignore[attr-defined]


async def test_recording_never_raises(caplog: pytest.LogCaptureFixture) -> None:
    class Broken(UsageRecorder):
        async def _add(self, usage: Usage) -> int:
            raise RuntimeError("database down")

        async def between(self, first: date, last: date) -> list[Usage]:
            return []

    await Broken().record(feature(TODAY, 1))

    assert "AI usage not recorded" in caplog.text


def guarded(responses: list[Any], **kwargs: Any) -> tuple[Harness, MemoryUsageRecorder]:
    harness = Harness(responses, **kwargs)
    recorder = MemoryUsageRecorder()
    harness.guard.usage = recorder
    return harness, recorder


async def test_the_guard_counts_tokens_and_cost_per_feature() -> None:
    harness, recorder = guarded([answer(), answer("See https://example.com")])

    await harness.complete()
    await unavailable(harness)

    [row] = await recorder.between(DAY, DAY)
    assert (row.kind, row.name, row.requests, row.failures) == ("feature", "qso_story", 2, 1)
    assert (row.input_tokens, row.output_tokens) == (4000, 800)
    assert row.cost_usd == Decimal("0.0008")


async def test_budget_refusals_are_counted_as_failed_requests() -> None:
    ledger = MemorySpendLedger()
    ledger.days[DAY] = Decimal("1.9999")
    harness, recorder = guarded([answer()], ledger=ledger)

    await unavailable(harness)

    [row] = await recorder.between(DAY, DAY)
    assert (row.requests, row.failures, row.cost_usd) == (1, 1, Decimal(0))


async def test_one_warning_a_day_past_80_percent_of_the_budget(
    caplog: pytest.LogCaptureFixture,
) -> None:
    ledger = MemorySpendLedger()
    ledger.days[DAY] = Decimal("1.5998")
    harness, _ = guarded([answer(), answer(), answer()], ledger=ledger)

    await harness.complete()  # 1.6002: past 80% of $2.
    await harness.complete()

    warnings = [r for r in caplog.records if getattr(r, "alert", None) == "budget_warning"]
    assert len(warnings) == 1
    assert warnings[0].levelno == logging.WARNING
    assert warnings[0].getMessage() == "AI spend has passed 80% of the daily budget"
    assert warnings[0].budget_usd == "2.00"  # type: ignore[attr-defined]


async def test_no_warning_below_80_percent(caplog: pytest.LogCaptureFixture) -> None:
    harness, _ = guarded([answer()], policy=GuardPolicy())

    await harness.complete()

    assert not [r for r in caplog.records if getattr(r, "alert", None)]


def test_ai_endpoints_are_counted_by_route_not_path(
    _memory_ai_usage: MemoryUsageRecorder,
) -> None:
    client = TestClient(create_app())

    client.get("/api/v1/qso-stories/7c1d2b6e-0000-4000-8000-000000000000")
    client.post("/api/v1/qso-stories/7c1d2b6e-0000-4000-8000-000000000001/flags", json={})
    client.get("/api/v1/forecasts/bands", params={"horizon_hours": 0})  # Not an AI endpoint.

    rows = _memory_ai_usage.rows
    names = sorted(name for (_, kind, name) in rows if kind == "endpoint")
    assert names == ["GET /qso-stories/{story_id}", "POST /qso-stories/{story_id}/flags"]
    # Stories are off (503): deliberately unavailable, not failing.
    assert all(totals.failures == 0 for totals in rows.values())
