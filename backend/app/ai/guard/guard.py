"""Every model call goes through ``GuardedModel`` (Phase 4 Story 2.3, ADR-011).

For one call, in order:

1. Rate limits: per visitor, and per story being regenerated.
2. Price: the model must have a known price (free providers cost nothing).
3. Budget: each attempt is charged its worst case against the UTC day's
   budget before it is sent; refused once the day would pass $2.
4. The attempt, under a per-attempt timeout.
5. Retries: only retryable provider errors (timeouts, overload, 5xx, 429),
   with exponential backoff and jitter, honouring ``retry-after``, within an
   overall deadline. Each retry is charged like a first attempt.
6. Settlement: the charge is corrected to the real cost from token usage.
7. Output validation and safety checks. A rejected answer is not retried:
   the same prompt would mostly fail the same way, and retries cost money.

Callers get a ``CompletionResponse`` or an ``AIUnavailableError``, whose
``user_message`` can be shown in place of the story (or the cached story is
served instead). Provider errors never reach callers.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal

from opentelemetry.trace import SpanKind

from app.ai.guard.budget import SpendLedger
from app.ai.guard.checks import OutputCheck, safety_check, validate_output
from app.ai.guard.errors import AIUnavailableError
from app.ai.guard.limits import RateLimiter, RateLimits
from app.ai.guard.pricing import ModelPrice, price_for
from app.ai.guard.usage import BUDGET_WARNING_SHARE, Usage, UsageRecorder
from app.ai.providers.base import LLMProvider
from app.ai.providers.contracts import (
    CompletionRequest,
    CompletionResponse,
    ProviderError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from app.logging.logger import get_logger
from app.observability.metrics import record_ai_request, set_ai_budget_ratio
from app.observability.tracing import start_span

logger = get_logger(__name__)


@dataclass(frozen=True)
class GuardPolicy:
    daily_budget_usd: Decimal = Decimal("2.00")
    max_attempts: int = 3
    attempt_timeout_seconds: float = 60.0
    # All attempts and waits together.
    deadline_seconds: float = 120.0
    backoff_base_seconds: float = 1.0
    backoff_max_seconds: float = 8.0
    # A rate limit asking for a longer wait than this ends the call.
    max_retry_after_seconds: float = 30.0
    limits: RateLimits = RateLimits()


def _today() -> date:
    return datetime.now(UTC).date()


def check_name(check: OutputCheck) -> str:
    return getattr(check, "__name__", type(check).__name__)


@dataclass
class _Call:
    """What one ``complete`` call did, for its summary log."""

    attempts: int = 0
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    provider_latency_ms: int = 0
    cost: Decimal = Decimal(0)
    # Each output check by name: "passed", or why it rejected the answer.
    checks: dict[str, str] = field(default_factory=dict)


class GuardedModel:
    def __init__(
        self,
        provider: LLMProvider,
        ledger: SpendLedger,
        policy: GuardPolicy = GuardPolicy(),
        *,
        checks: Sequence[OutputCheck] = (safety_check,),
        today: Callable[[], date] = _today,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        jitter: Callable[[], float] = random.random,
        usage: UsageRecorder | None = None,
    ) -> None:
        self.provider = provider
        self.ledger = ledger
        self.policy = policy
        self.checks = tuple(checks)
        self.limiter = RateLimiter(policy.limits, clock=clock)
        self._today = today
        self._sleep = sleep
        self._clock = clock
        self._jitter = jitter
        self.usage = usage
        self._budget_warned: date | None = None

    async def complete(
        self,
        request: CompletionRequest,
        *,
        visitor: str,
        regeneration_of: str | None = None,
        checks: Sequence[OutputCheck] = (),
        follow_up: bool = False,
    ) -> CompletionResponse:
        """One validated answer, or ``AIUnavailableError``.

        ``visitor`` identifies who asked (hashed by the API layer).
        ``regeneration_of`` names the story when a visitor asks for a new
        version of one; those are limited per story. ``checks`` are extra
        output checks for this call, after the standard ones. ``follow_up``
        marks a further call within the same request (a revision): it is
        charged to the budget like any call, but not to the rate limits again.
        """

        call = _Call()
        started = self._clock()
        with start_span(
            "ai.complete",
            tracer_name="radio_atlas.ai",
            attributes={
                "ai.purpose": request.purpose,
                "ai.provider": self.provider.name,
                "ai.template": request.template,
                "ai.follow_up": follow_up,
                "ai.regeneration": regeneration_of is not None,
            },
        ) as span:
            try:
                response = await self._complete(
                    request, call, visitor, regeneration_of, checks, follow_up
                )
            except AIUnavailableError as error:
                span.set_attribute("ai.outcome", error.reason)
                span.set_attribute("ai.attempts", call.attempts)
                span.set_attribute("ai.input_tokens", call.input_tokens)
                span.set_attribute("ai.output_tokens", call.output_tokens)
                span.set_attribute("ai.cost_usd", float(call.cost))
                self._summary(
                    error.reason, request, call, started, follow_up, regeneration_of, str(error)
                )
                await self._record_usage(request, call, failed=True)
                raise
            span.set_attribute("ai.outcome", "completed")
            span.set_attribute("ai.model", call.model or self.provider.model_for(request))
            span.set_attribute("ai.attempts", call.attempts)
            span.set_attribute("ai.input_tokens", call.input_tokens)
            span.set_attribute("ai.output_tokens", call.output_tokens)
            span.set_attribute("ai.cost_usd", float(call.cost))
            self._summary("completed", request, call, started, follow_up, regeneration_of)
            await self._record_usage(request, call, failed=False)
            return response

    async def _record_usage(self, request: CompletionRequest, call: _Call, *, failed: bool) -> None:
        if self.usage is None:
            return
        await self.usage.record(
            Usage(
                day=self._today(),
                kind="feature",
                name=request.purpose,
                requests=1,
                failures=int(failed),
                input_tokens=call.input_tokens,
                output_tokens=call.output_tokens,
                cost_usd=call.cost,
            )
        )

    async def _warn_on_budget(self, day: date) -> None:
        """One warning a day once spend passes 80% of the budget."""

        if not self.policy.daily_budget_usd:
            return
        spent = await self.ledger.spent(day)
        set_ai_budget_ratio(
            provider=self.provider.name,
            spent_usd=spent,
            budget_usd=self.policy.daily_budget_usd,
        )
        if self._budget_warned == day:
            return
        if spent >= BUDGET_WARNING_SHARE * self.policy.daily_budget_usd:
            self._budget_warned = day
            logger.warning(
                "AI spend has passed 80% of the daily budget",
                extra={
                    "operation": "ai_usage_alert",
                    "alert": "budget_warning",
                    "day": day.isoformat(),
                    "spent_usd": str(spent),
                    "budget_usd": str(self.policy.daily_budget_usd),
                },
            )

    async def _complete(
        self,
        request: CompletionRequest,
        call: _Call,
        visitor: str,
        regeneration_of: str | None,
        checks: Sequence[OutputCheck],
        follow_up: bool,
    ) -> CompletionResponse:
        blocked = None if follow_up else self.limiter.check(visitor, regeneration_of)
        if blocked is not None:
            limit, wait = blocked
            raise AIUnavailableError(
                "rate_limited", f"{limit} limit reached", retry_after_seconds=wait
            )
        model = self.provider.model_for(request)
        price = price_for(self.provider.name, model)
        if price is None:
            raise AIUnavailableError(
                "misconfigured", f"no price is known for {self.provider.name}/{model}"
            )
        if not follow_up:
            self.limiter.record(visitor, regeneration_of)

        response = await self._attempts(request, price, call)
        for check in (*self.checks, *checks):
            reason = check(response)
            call.checks[check_name(check)] = reason or "passed"
            if reason is not None:
                self._log("rejected", request, response=response, reason=reason)
                raise AIUnavailableError("output_rejected", reason)
        return response

    async def _attempts(
        self, request: CompletionRequest, price: ModelPrice, call: _Call
    ) -> CompletionResponse:
        policy = self.policy
        started = self._clock()
        for attempt in range(1, policy.max_attempts + 1):
            call.attempts = attempt
            day = self._today()
            charge = price.worst_case(request)
            if charge and not await self.ledger.try_charge(
                day, charge, budget=policy.daily_budget_usd
            ):
                self._log("budget_exhausted", request, attempt=attempt)
                raise AIUnavailableError("budget_exhausted", f"daily budget reached on {day}")

            remaining = policy.deadline_seconds - (self._clock() - started)
            try:
                with start_span(
                    "ai.provider.attempt",
                    tracer_name="radio_atlas.ai",
                    kind=SpanKind.CLIENT,
                    attributes={
                        "ai.provider": self.provider.name,
                        "ai.attempt": attempt,
                        "ai.purpose": request.purpose,
                    },
                ) as attempt_span:
                    async with asyncio.timeout(min(policy.attempt_timeout_seconds, remaining)):
                        response = await self.provider.complete(request)
                    attempt_span.set_attribute("ai.model", response.model)
                    attempt_span.set_attribute("ai.provider_latency_ms", response.latency_ms)
            except TimeoutError:
                error: ProviderError = ProviderTimeoutError(
                    "attempt timed out", provider=self.provider.name
                )
            except ProviderError as provider_error:
                error = provider_error
            else:
                cost = price.cost(response.usage)
                if charge > cost:
                    await self.ledger.refund(day, charge - cost)
                call.model = response.model
                call.input_tokens += response.usage.input_tokens
                call.output_tokens += response.usage.output_tokens
                call.provider_latency_ms += response.latency_ms
                call.cost += cost
                if charge:
                    await self._warn_on_budget(day)
                self._log("completed", request, response=response, attempt=attempt, cost=cost)
                reason = validate_output(response, request)
                call.checks["validate_output"] = reason or "passed"
                if reason is not None:
                    self._log("rejected", request, response=response, reason=reason)
                    raise AIUnavailableError(
                        "refused" if response.refused else "output_rejected", reason
                    )
                return response

            self._log("failed", request, attempt=attempt, reason=str(error))
            if not error.retryable:
                # Credentials, an unknown model, a bad request: retrying won't help.
                raise AIUnavailableError("misconfigured", str(error)) from error
            wait = self._backoff(attempt, error)
            elapsed = self._clock() - started
            if (
                attempt == policy.max_attempts
                or wait is None
                or elapsed + wait >= policy.deadline_seconds
            ):
                raise AIUnavailableError(
                    "provider_unavailable",
                    f"gave up after {attempt} attempt(s): {error}",
                    retry_after_seconds=(
                        error.retry_after_seconds
                        if isinstance(error, ProviderRateLimitError)
                        else None
                    ),
                ) from error
            await self._sleep(wait)
        raise AssertionError("unreachable")

    def _backoff(self, attempt: int, error: ProviderError) -> float | None:
        policy = self.policy
        if isinstance(error, ProviderRateLimitError) and error.retry_after_seconds is not None:
            if error.retry_after_seconds > policy.max_retry_after_seconds:
                return None
            return error.retry_after_seconds
        ceiling = min(
            policy.backoff_max_seconds, policy.backoff_base_seconds * 2.0 ** (attempt - 1)
        )
        # Full jitter, but never less than half the ceiling.
        return ceiling * (0.5 + self._jitter() / 2)

    def _log(
        self,
        outcome: str,
        request: CompletionRequest,
        *,
        response: CompletionResponse | None = None,
        attempt: int | None = None,
        cost: Decimal | None = None,
        reason: str | None = None,
    ) -> None:
        extra: dict[str, object] = {
            "operation": "ai_call",
            "outcome": outcome,
            "purpose": request.purpose,
            "template": request.template,
            "provider": self.provider.name,
        }
        if attempt is not None:
            extra["attempt"] = attempt
        if response is not None:
            extra |= {
                "model": response.model,
                "request_id": response.request_id,
                "input_tokens": response.usage.input_tokens,
                "output_tokens": response.usage.output_tokens,
                "latency_ms": response.latency_ms,
            }
        if cost is not None:
            extra["cost_usd"] = str(cost)
        if reason is not None:
            extra["reason"] = reason
        level = logger.info if outcome == "completed" else logger.warning
        level("AI call %s", outcome, extra=extra)

    def _summary(
        self,
        outcome: str,
        request: CompletionRequest,
        call: _Call,
        started: float,
        follow_up: bool,
        regeneration_of: str | None,
        detail: str | None = None,
    ) -> None:
        """One record per ``complete`` call, whatever happened.

        Never includes the prompt, the answer or the visitor: only what the
        call was for, how long it took, what it used and what the checks said.
        """

        elapsed_seconds = max(self._clock() - started, 0.0)
        model_name = call.model or self.provider.model_for(request)
        record_ai_request(
            purpose=request.purpose,
            provider=self.provider.name,
            model=model_name,
            outcome=outcome,
            input_tokens=call.input_tokens,
            output_tokens=call.output_tokens,
            cost_usd=call.cost,
            duration_seconds=elapsed_seconds,
        )
        extra: dict[str, object] = {
            "operation": "ai_request",
            "outcome": outcome,
            "purpose": request.purpose,
            "template": request.template,
            "template_hash": request.template_hash,
            "provider": self.provider.name,
            "model": model_name,
            "attempts": call.attempts,
            "input_tokens": call.input_tokens,
            "output_tokens": call.output_tokens,
            "cost_usd": str(call.cost),
            "latency_ms": round(elapsed_seconds * 1000),
            "provider_latency_ms": call.provider_latency_ms,
            "checks": dict(call.checks),
            "follow_up": follow_up,
            "regeneration": regeneration_of is not None,
        }
        if detail is not None:
            extra["detail"] = detail
        if outcome == "completed":
            logger.info("AI request completed", extra=extra)
        elif outcome == "budget_exhausted":
            logger.error("AI request refused: daily budget reached", extra=extra)
        else:
            logger.warning("AI request %s", outcome, extra=extra)
