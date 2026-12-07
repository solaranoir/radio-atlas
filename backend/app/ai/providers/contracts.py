"""What AI features send to a model provider and get back (Phase 4 Story 2.1).

Features build a ``CompletionRequest`` and receive a ``CompletionResponse``,
or a stream of ``TextDelta`` events ending in one ``StreamEnd``. Nothing here
names a vendor: the Anthropic adapter (Story 2.2), the mock providers and any
later local-model adapter all speak these types (ADR-003).

Every request sets ``max_tokens`` (ADR-011), and every response reports its
token usage, from which the budget (Story 2.3) records the cost of the call.
Failures are ``ProviderError`` subclasses that say whether a retry could help.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Role = Literal["user", "assistant"]
# Why generation stopped. ``refusal``: the model declined (content safety);
# ``other``: a provider-specific reason the caller should treat as failure.
StopReason = Literal["end_turn", "max_tokens", "stop_sequence", "refusal", "other"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Message(_Frozen):
    role: Role
    content: str = Field(min_length=1)


class CompletionRequest(_Frozen):
    """One generation: instructions, conversation and limits.

    There is no ``temperature``: Claude Haiku 5.5 rejects non-default values,
    and newer API versions reject the field on every model. Prompts steer
    the output instead.

    ``model`` overrides the provider's configured default. ``json_schema``
    asks for output that matches a JSON Schema; providers that cannot enforce
    it still pass it on as an instruction, and callers validate the result.
    ``purpose`` names the feature (for example ``qso_story``) for logs and
    cost reports, and ``template`` and ``template_hash`` the prompt it came
    from; none of them is sent to the model.
    """

    system: str = ""
    messages: tuple[Message, ...] = Field(min_length=1)
    max_tokens: int = Field(gt=0, le=32_000)
    stop_sequences: tuple[str, ...] = ()
    model: str | None = None
    json_schema: dict[str, Any] | None = None
    purpose: str = Field(default="unspecified", min_length=1, max_length=64)
    # The prompt template and its content hash, for logs; not sent to the model.
    template: str | None = Field(default=None, max_length=80)
    template_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _starts_with_user(self) -> CompletionRequest:
        if self.messages[0].role != "user":
            raise ValueError("the first message must come from the user")
        return self

    def fingerprint(self) -> str:
        """SHA-256 of everything sent to the model: the key for recorded responses."""

        payload = self.model_dump(mode="json", exclude={"purpose", "template", "template_hash"})
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()


class TokenUsage(_Frozen):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_input_tokens: int = Field(default=0, ge=0)
    cache_creation_input_tokens: int = Field(default=0, ge=0)

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_input_tokens
            + self.cache_creation_input_tokens
        )


class CompletionResponse(_Frozen):
    text: str
    model: str
    provider: str
    stop_reason: StopReason
    usage: TokenUsage
    # The provider's id for the call, for support requests and log correlation.
    request_id: str | None = None
    latency_ms: int = Field(default=0, ge=0)

    @property
    def truncated(self) -> bool:
        """True when output stopped at ``max_tokens``: likely incomplete."""

        return self.stop_reason == "max_tokens"

    @property
    def refused(self) -> bool:
        return self.stop_reason == "refusal"


class TextDelta(_Frozen):
    """The next piece of generated text."""

    type: Literal["text_delta"] = "text_delta"
    text: str


class StreamEnd(_Frozen):
    """The last event of every successful stream: the whole response and its usage."""

    type: Literal["end"] = "end"
    response: CompletionResponse


StreamEvent = TextDelta | StreamEnd


class ProviderError(Exception):
    """A provider call failed. ``retryable`` says whether trying again could help."""

    retryable = False

    def __init__(self, message: str, *, provider: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code


class ProviderTimeoutError(ProviderError):
    retryable = True


class ProviderUnavailableError(ProviderError):
    """Overloaded, a server error, or a network failure."""

    retryable = True


class ProviderRateLimitError(ProviderError):
    retryable = True

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        status_code: int | None = 429,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message, provider=provider, status_code=status_code)
        self.retry_after_seconds = retry_after_seconds


class ProviderAuthError(ProviderError):
    """Missing or rejected credentials: a configuration problem, never retried."""


class ProviderRequestError(ProviderError):
    """The provider rejected the request itself (bad parameters, too long)."""
