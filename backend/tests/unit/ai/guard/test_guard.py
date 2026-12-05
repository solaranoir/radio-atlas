"""GuardedModel with scripted providers: no network, no cost."""

import asyncio
import json
from datetime import date
from decimal import Decimal
from typing import Any, get_args

import pytest

from app.ai.guard.budget import MemorySpendLedger
from app.ai.guard.errors import AIUnavailableError, UnavailableReason
from app.ai.guard.guard import GuardedModel, GuardPolicy
from app.ai.guard.limits import RateLimits
from app.ai.guard.pricing import PRICES
from app.ai.providers.contracts import (
    CompletionRequest,
    CompletionResponse,
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderRequestError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    TokenUsage,
)
from app.ai.providers.mock import BrokenStream, MockLLMProvider, Scripted

DAY = date(2026, 12, 5)
HAIKU = PRICES["claude-haiku-5-5"]
STORY = "The 20m band opened from Europe to Japan after 0700 UTC as the K index fell."


def request(**overrides: Any) -> CompletionRequest:
    data: dict[str, Any] = {
        "system": "Explain propagation from the evidence only.",
        "messages": [{"role": "user", "content": "Explain the 20m opening."}],
        "max_tokens": 1000,
        "purpose": "qso_story",
    }
    data.update(overrides)
    return CompletionRequest.model_validate(data)


def answer(text: str = STORY, **overrides: Any) -> CompletionResponse:
    data: dict[str, Any] = {
        "text": text,
        "model": "claude-haiku-5-5",
        "provider": "paid",
        "stop_reason": "end_turn",
        "usage": TokenUsage(input_tokens=2000, output_tokens=400),
        "request_id": "req_1",
        "latency_ms": 900,
    }
    data.update(overrides)
    return CompletionResponse.model_validate(data)


class Harness:
    def __init__(
        self,
        responses: list[Scripted],
        policy: GuardPolicy | None = None,
        ledger: MemorySpendLedger | None = None,
    ) -> None:
        self.provider = MockLLMProvider(responses, name="paid", model="claude-haiku-5-5")
        self.ledger = ledger or MemorySpendLedger()
        self.sleeps: list[float] = []
        self.now = 0.0
        self.guard = GuardedModel(
            self.provider,
            self.ledger,
            policy or GuardPolicy(),
            today=lambda: DAY,
            sleep=self._sleep,
            clock=lambda: self.now,
            jitter=lambda: 1.0,
        )

    async def _sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    async def complete(self, **kwargs: Any) -> CompletionResponse:
        return await self.guard.complete(
            kwargs.pop("request", request()), **{"visitor": "v1", **kwargs}
        )


async def unavailable(harness: Harness, **kwargs: Any) -> AIUnavailableError:
    with pytest.raises(AIUnavailableError) as raised:
        await harness.complete(**kwargs)
    return raised.value


# Success and spend


async def test_a_good_answer_is_returned_and_charged_its_real_cost() -> None:
    harness = Harness([answer()])

    response = await harness.complete()

    assert response.text == STORY
    assert await harness.ledger.spent(DAY) == HAIKU.cost(answer().usage)
    assert harness.ledger.attempts[DAY] == 1


def test_haiku_prices() -> None:
    usage = TokenUsage(
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cache_read_input_tokens=1_000_000,
        cache_creation_input_tokens=1_000_000,
    )
    # $0.10 in, $0.50 out, reads at 0.1x and writes at 1.25x of input.
    assert HAIKU.cost(usage) == Decimal("0.10") + Decimal("0.50") + Decimal("0.01") + Decimal(
        "0.125"
    )


async def test_free_providers_never_touch_the_ledger() -> None:
    guard = GuardedModel(MockLLMProvider(), MemorySpendLedger())

    await guard.complete(request(), visitor="v1")

    assert guard.ledger.days == {}  # type: ignore[attr-defined]


async def test_an_unpriced_model_is_refused_before_any_call() -> None:
    provider = MockLLMProvider([answer()], name="paid", model="claude-opus-5-5")
    guard = GuardedModel(provider, MemorySpendLedger())

    with pytest.raises(AIUnavailableError) as raised:
        await guard.complete(request(), visitor="v1")

    assert raised.value.reason == "misconfigured"
    assert provider.requests == []


# The daily budget


async def test_calls_stop_once_the_budget_is_spent() -> None:
    ledger = MemorySpendLedger()
    ledger.days[DAY] = Decimal("1.9999")
    harness = Harness([answer()], ledger=ledger)

    error = await unavailable(harness)

    assert error.reason == "budget_exhausted"
    assert "00:00 UTC" in error.user_message
    assert harness.provider.requests == []
    assert ledger.days[DAY] == Decimal("1.9999")
    assert ledger.refused[DAY] == 1


async def test_the_budget_is_per_utc_day() -> None:
    ledger = MemorySpendLedger()
    ledger.days[date(2026, 12, 4)] = Decimal("2.00")
    harness = Harness([answer()], ledger=ledger)

    assert (await harness.complete()).text == STORY


async def test_the_budget_holds_under_concurrent_calls() -> None:
    # Room for exactly three worst-case charges.
    worst = HAIKU.worst_case(request())
    policy = GuardPolicy(daily_budget_usd=worst * 3, limits=RateLimits(visitor_calls=100))
    harness = Harness([answer() for _ in range(10)], policy=policy)

    results = await asyncio.gather(
        *(harness.complete(visitor=f"v{n}") for n in range(10)), return_exceptions=True
    )

    served = [result for result in results if isinstance(result, CompletionResponse)]
    refused = [result for result in results if isinstance(result, AIUnavailableError)]
    assert len(served) >= 3
    assert all(error.reason == "budget_exhausted" for error in refused)
    assert await harness.ledger.spent(DAY) <= policy.daily_budget_usd


async def test_every_retry_is_charged() -> None:
    harness = Harness(
        [ProviderUnavailableError("overloaded", provider="paid", status_code=529), answer()]
    )

    await harness.complete()

    worst = HAIKU.worst_case(request())
    assert harness.ledger.attempts[DAY] == 2
    # The failed attempt keeps its worst case; the good one is settled.
    assert await harness.ledger.spent(DAY) == worst + HAIKU.cost(answer().usage)


# Retries, backoff and timeouts


async def test_retryable_failures_back_off_then_succeed() -> None:
    harness = Harness(
        [
            ProviderUnavailableError("overloaded", provider="paid", status_code=529),
            ProviderTimeoutError("slow", provider="paid"),
            answer(),
        ]
    )

    assert (await harness.complete()).text == STORY
    assert harness.sleeps == [1.0, 2.0]


async def test_a_broken_stream_is_retried() -> None:
    harness = Harness(
        [BrokenStream("The 20m", ProviderUnavailableError("reset", provider="paid")), answer()]
    )

    assert (await harness.complete()).text == STORY


async def test_retries_give_up_after_max_attempts() -> None:
    failure = ProviderUnavailableError("down", provider="paid", status_code=503)
    harness = Harness([failure, failure, failure, answer()])

    error = await unavailable(harness)

    assert error.reason == "provider_unavailable"
    assert "3 attempt" in error.detail
    assert len(harness.provider.requests) == 3
    assert harness.sleeps == [1.0, 2.0]


async def test_rate_limits_wait_for_retry_after() -> None:
    harness = Harness(
        [ProviderRateLimitError("slow down", provider="paid", retry_after_seconds=12), answer()]
    )

    await harness.complete()

    assert harness.sleeps == [12]


async def test_a_long_retry_after_ends_the_call() -> None:
    harness = Harness(
        [ProviderRateLimitError("slow down", provider="paid", retry_after_seconds=300), answer()]
    )

    error = await unavailable(harness)

    assert error.reason == "provider_unavailable"
    assert error.retry_after_seconds == 300
    assert harness.sleeps == []


async def test_the_overall_deadline_stops_retries() -> None:
    # The first backoff (1 s) would end past the deadline.
    policy = GuardPolicy(deadline_seconds=0.9)
    failure = ProviderUnavailableError("down", provider="paid")
    harness = Harness([failure, failure, answer()], policy=policy)

    error = await unavailable(harness)

    assert error.reason == "provider_unavailable"
    assert len(harness.provider.requests) == 1


@pytest.mark.parametrize(
    "failure",
    [
        ProviderAuthError("bad key", provider="paid", status_code=401),
        ProviderRequestError("unknown model", provider="paid", status_code=404),
    ],
)
async def test_permanent_failures_are_not_retried(failure: Exception) -> None:
    harness = Harness([failure, answer()])  # type: ignore[list-item]

    error = await unavailable(harness)

    assert error.reason == "misconfigured"
    assert len(harness.provider.requests) == 1
    assert "key" not in error.user_message


async def test_a_hung_attempt_times_out_and_is_retried() -> None:
    class Hangs(MockLLMProvider):
        async def complete(self, request: CompletionRequest) -> CompletionResponse:
            if not self.requests:
                self.requests.append(request)
                await asyncio.Event().wait()
            return await super().complete(request)

    provider = Hangs([answer()], name="paid", model="claude-haiku-5-5")
    guard = GuardedModel(
        provider,
        MemorySpendLedger(),
        GuardPolicy(attempt_timeout_seconds=0.05, backoff_base_seconds=0.0),
    )

    assert (await guard.complete(request(), visitor="v1")).text == STORY


# Output validation and safety


@pytest.mark.parametrize(
    ("response", "reason", "detail"),
    [
        (answer(stop_reason="refusal", text=""), "refused", "refused"),
        (answer(stop_reason="max_tokens"), "output_rejected", "cut off"),
        (answer(text="  \n"), "output_rejected", "empty"),
        (answer(text="See https://example.com for more."), "output_rejected", "link"),
        (answer(text="Opening <script>alert(1)</script>"), "output_rejected", "markup"),
        (answer(text="Contact me at op@example.org."), "output_rejected", "email"),
        (answer(text="Band\x00opened"), "output_rejected", "control"),
    ],
)
async def test_bad_answers_are_rejected_and_not_retried(
    response: CompletionResponse, reason: str, detail: str
) -> None:
    harness = Harness([response, answer()])

    error = await unavailable(harness)

    assert error.reason == reason
    assert detail in error.detail
    assert len(harness.provider.requests) == 1
    # A rejected answer is still paid for.
    assert await harness.ledger.spent(DAY) == HAIKU.cost(response.usage)


@pytest.mark.parametrize(
    "text",
    [
        "Signals on 14.074 MHz peaked at +12 dB around 2026-12-05 07:00 UTC.",
        "JA1ABC and G4XYZ worked 1,234 times; SFI 145, K < 3.",
        "Openings < 2 hours long are common; the a index > 20 means storms.",
    ],
)
async def test_ordinary_propagation_text_passes(text: str) -> None:
    harness = Harness([answer(text=text)])

    assert (await harness.complete()).text == text


SCHEMA = {
    "type": "object",
    "properties": {"story": {"type": "string"}, "bands": {"type": "array"}},
    "required": ["story", "bands"],
}


@pytest.mark.parametrize(
    ("text", "detail"),
    [
        ('{"story": "x"', "not valid JSON"),
        ('["story"]', "not a JSON object"),
        ('{"story": "x"}', "missing bands"),
        ('{"story": "Read www.evil.example/now", "bands": []}', "link"),
    ],
)
async def test_structured_answers_are_checked(text: str, detail: str) -> None:
    harness = Harness([answer(text=text)])

    error = await unavailable(harness, request=request(json_schema=SCHEMA))

    assert detail in error.detail


async def test_structured_answers_pass() -> None:
    text = json.dumps({"story": STORY, "bands": ["20m"]})
    harness = Harness([answer(text=text)])

    assert (await harness.complete(request=request(json_schema=SCHEMA))).text == text


async def test_callers_can_add_checks() -> None:
    harness = Harness([answer()])

    error = await unavailable(
        harness, checks=[lambda response: None if "40m" in response.text else "no 40m"]
    )

    assert error.detail == "no 40m"


# Rate limits


async def test_visitors_are_rate_limited() -> None:
    policy = GuardPolicy(limits=RateLimits(visitor_calls=2))
    harness = Harness([answer(), answer(), answer(), answer()], policy=policy)

    await harness.complete()
    await harness.complete()
    error = await unavailable(harness)

    assert error.reason == "rate_limited"
    assert error.retry_after_seconds == 3600
    assert len(harness.provider.requests) == 2
    # Another visitor is unaffected.
    await harness.complete(visitor="v2")


async def test_regenerations_are_limited_per_story() -> None:
    policy = GuardPolicy(limits=RateLimits(regenerations=1))
    harness = Harness([answer(), answer(), answer()], policy=policy)

    await harness.complete(regeneration_of="story-1")
    error = await unavailable(harness, visitor="v2", regeneration_of="story-1")
    await harness.complete(regeneration_of="story-2")

    assert error.reason == "rate_limited"
    assert "regeneration" in error.detail


async def test_every_reason_has_a_message_for_visitors() -> None:
    for reason in get_args(UnavailableReason):
        message = AIUnavailableError(reason, "detail").user_message
        assert message and "detail" not in message
