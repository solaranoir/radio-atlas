"""Choose the model provider from settings (Phase 4 Story 2.1)."""

from __future__ import annotations

from app.ai.providers.base import LLMProvider
from app.ai.providers.mock import MockLLMProvider
from app.config import Settings


def get_llm_provider(settings: Settings) -> LLMProvider:
    """The provider ``RADIO_ATLAS_AI_PROVIDER`` names; ``mock`` unless set."""

    if settings.radio_atlas_ai_provider == "mock":
        return MockLLMProvider()
    raise ValueError(f"Unknown AI provider: {settings.radio_atlas_ai_provider}")
