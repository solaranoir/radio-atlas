"""The one error AI features see when a model answer can't be had."""

from __future__ import annotations

from typing import Literal

UnavailableReason = Literal[
    # The day's spend has reached the budget (ADR-011); try again after midnight UTC.
    "budget_exhausted",
    # This visitor, or this story's regenerations, hit a rate limit.
    "rate_limited",
    # The provider failed after retries: timeouts, overload, server errors.
    "provider_unavailable",
    # The answer failed output validation or a safety check.
    "output_rejected",
    # The model declined to answer.
    "refused",
    # A configuration problem: credentials, an unknown model, a bad request.
    "misconfigured",
]

_MESSAGES: dict[UnavailableReason, str] = {
    "budget_exhausted": "Today's AI budget has been used. New stories return after 00:00 UTC.",
    "rate_limited": "Too many requests. Please try again later.",
    "provider_unavailable": "The AI service is not responding. Please try again later.",
    "output_rejected": "The generated story did not pass our checks.",
    "refused": "A story could not be written for this event.",
    "misconfigured": "AI stories are not available right now.",
}


class AIUnavailableError(Exception):
    """No answer this time. ``user_message`` is safe to show; ``detail`` is for logs.

    Callers serve a cached story or a "story unavailable" response instead
    (ADR-011). Provider errors never reach them directly.
    """

    def __init__(
        self,
        reason: UnavailableReason,
        detail: str,
        *,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail
        self.retry_after_seconds = retry_after_seconds

    @property
    def user_message(self) -> str:
        return _MESSAGES[self.reason]
