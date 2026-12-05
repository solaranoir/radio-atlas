"""The guarded model the application uses, from settings."""

from __future__ import annotations

from app.ai.guard.budget import DatabaseSpendLedger, MemorySpendLedger, SpendLedger
from app.ai.guard.guard import GuardedModel, GuardPolicy
from app.ai.guard.limits import RateLimits
from app.ai.guard.pricing import FREE_PROVIDERS
from app.ai.providers.factory import get_llm_provider
from app.config import Settings
from app.infrastructure.database.session import create_session


def get_guarded_model(settings: Settings) -> GuardedModel:
    provider = get_llm_provider(settings)
    # Free providers never touch the database; paid ones share the stored budget.
    ledger: SpendLedger = (
        MemorySpendLedger()
        if provider.name in FREE_PROVIDERS
        else DatabaseSpendLedger(create_session)
    )
    policy = GuardPolicy(
        daily_budget_usd=settings.radio_atlas_ai_daily_budget_usd,
        attempt_timeout_seconds=settings.radio_atlas_ai_timeout_seconds,
        deadline_seconds=2 * settings.radio_atlas_ai_timeout_seconds,
        limits=RateLimits(
            visitor_calls=settings.radio_atlas_ai_visitor_calls_per_hour,
            regenerations=settings.radio_atlas_ai_regenerations_per_day,
        ),
    )
    return GuardedModel(provider, ledger, policy)
