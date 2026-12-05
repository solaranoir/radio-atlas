"""What model calls cost, from token usage (ADR-011)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.ai.providers.contracts import CompletionRequest, TokenUsage

MILLION = Decimal(1_000_000)
# Conservative characters per token for estimating a prompt before it is sent:
# fewer characters per token means more tokens, so the estimate errs high.
ESTIMATE_CHARS_PER_TOKEN = 3


@dataclass(frozen=True)
class ModelPrice:
    """US dollars per million tokens."""

    input: Decimal
    output: Decimal
    # Prompt-cache reads and 5-minute cache writes, as multiples of input.
    cache_read_factor: Decimal = Decimal("0.1")
    cache_write_factor: Decimal = Decimal("1.25")

    def cost(self, usage: TokenUsage) -> Decimal:
        return (
            usage.input_tokens * self.input
            + usage.output_tokens * self.output
            + usage.cache_read_input_tokens * self.input * self.cache_read_factor
            + usage.cache_creation_input_tokens * self.input * self.cache_write_factor
        ) / MILLION

    def worst_case(self, request: CompletionRequest) -> Decimal:
        """An upper estimate before the call: the whole prompt at full price, all of max_tokens."""

        return (
            estimate_input_tokens(request) * self.input * self.cache_write_factor
            + request.max_tokens * self.output
        ) / MILLION


FREE = ModelPrice(input=Decimal(0), output=Decimal(0))

# Anthropic's published prices, December 2026 (ADR-011).
PRICES: dict[str, ModelPrice] = {
    "claude-haiku-5-5": ModelPrice(input=Decimal("0.10"), output=Decimal("0.50")),
}

# Providers that never bill.
FREE_PROVIDERS = frozenset({"mock", "recorded"})


def estimate_input_tokens(request: CompletionRequest) -> int:
    characters = len(request.system) + sum(len(message.content) for message in request.messages)
    if request.json_schema is not None:
        characters += len(str(request.json_schema))
    return -(-characters // ESTIMATE_CHARS_PER_TOKEN)


def price_for(provider: str, model: str) -> ModelPrice | None:
    """The price of a model, ``FREE`` for free providers, ``None`` if unknown."""

    if provider in FREE_PROVIDERS:
        return FREE
    return PRICES.get(model)
