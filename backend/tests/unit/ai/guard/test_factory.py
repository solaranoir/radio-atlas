from decimal import Decimal

import pytest

from app.ai.guard.budget import DatabaseSpendLedger, MemorySpendLedger
from app.ai.guard.factory import get_guarded_model
from app.config import Settings


def test_mock_uses_a_memory_ledger() -> None:
    model = get_guarded_model(Settings(radio_atlas_database_url="postgresql://unused/db"))

    assert isinstance(model.ledger, MemorySpendLedger)
    assert model.policy.daily_budget_usd == Decimal("2.00")
    assert model.policy.limits.visitor_calls == 10
    assert model.policy.limits.regenerations == 3


def test_anthropic_uses_the_stored_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    settings = Settings(
        radio_atlas_database_url="postgresql://unused/db",
        radio_atlas_ai_provider="anthropic",
        radio_atlas_ai_daily_budget_usd=Decimal("0.50"),
        radio_atlas_ai_timeout_seconds=30,
    )

    model = get_guarded_model(settings)

    assert isinstance(model.ledger, DatabaseSpendLedger)
    assert model.policy.daily_budget_usd == Decimal("0.50")
    assert model.policy.attempt_timeout_seconds == 30
    assert model.policy.deadline_seconds == 60
