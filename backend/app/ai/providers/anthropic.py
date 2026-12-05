"""Claude through the official Anthropic SDK (Phase 4 Story 2.2, ADR-011).

Translates between the provider contracts and the Messages API:

- Requests: ``max_tokens`` always set; effort from settings (Claude Haiku 5.5
  always thinks, and thinking tokens are billed as output, so the default is
  ``low``); a JSON Schema becomes ``output_config.format``. Requests ending
  in an assistant message (prefill) are refused before any call, because
  Haiku 5.5 rejects them.
- Responses: text blocks only (thinking is dropped), usage including cache
  tokens, the request id, and stop reasons in the contract's terms.
- Errors: SDK exceptions become ``ProviderError`` subclasses. The SDK's own
  retries are off (``max_retries=0``): Story 2.3 retries, so that every
  attempt is counted against the daily budget.

The API key comes from ``ANTHROPIC_API_KEY`` (resolved by the SDK). Calls
cost money: nothing here runs unless ``RADIO_ATLAS_AI_PROVIDER=anthropic``.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import Any, Literal

import anthropic
from anthropic.types import Message

from app.ai.providers.base import LLMProvider
from app.ai.providers.contracts import (
    CompletionRequest,
    CompletionResponse,
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderRequestError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    StopReason,
    StreamEnd,
    StreamEvent,
    TextDelta,
    TokenUsage,
)

PROVIDER = "anthropic"
DEFAULT_MODEL = "claude-haiku-5-5"
Effort = Literal["low", "medium", "high"]

_STOP_REASONS: dict[str, StopReason] = {
    "end_turn": "end_turn",
    "max_tokens": "max_tokens",
    # Output cut off by the context window: as incomplete as max_tokens.
    "model_context_window_exceeded": "max_tokens",
    "stop_sequence": "stop_sequence",
    "refusal": "refusal",
}


def build_params(request: CompletionRequest, *, model: str, effort: Effort) -> dict[str, Any]:
    """The Messages API parameters for a request."""

    if request.messages[-1].role == "assistant":
        raise ProviderRequestError(
            "requests must end with a user message (Claude Haiku 5.5 rejects prefill); "
            "use json_schema for structured output",
            provider=PROVIDER,
        )
    output_config: dict[str, Any] = {"effort": effort}
    if request.json_schema is not None:
        output_config["format"] = {"type": "json_schema", "schema": request.json_schema}
    params: dict[str, Any] = {
        "model": model,
        "max_tokens": request.max_tokens,
        "messages": [
            {"role": message.role, "content": message.content} for message in request.messages
        ],
        "output_config": output_config,
    }
    if request.system:
        params["system"] = request.system
    if request.stop_sequences:
        params["stop_sequences"] = list(request.stop_sequences)
    return params


def parse_message(
    message: Message, *, request_id: str | None, latency_ms: int
) -> CompletionResponse:
    usage = message.usage
    return CompletionResponse(
        text="".join(block.text for block in message.content if block.type == "text"),
        model=message.model,
        provider=PROVIDER,
        stop_reason=_STOP_REASONS.get(message.stop_reason or "", "other"),
        usage=TokenUsage(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_input_tokens=usage.cache_read_input_tokens or 0,
            cache_creation_input_tokens=usage.cache_creation_input_tokens or 0,
        ),
        request_id=request_id,
        latency_ms=latency_ms,
    )


def _retry_after(error: anthropic.APIStatusError) -> float | None:
    value = error.response.headers.get("retry-after")
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def translate_error(error: anthropic.AnthropicError) -> ProviderError:
    """The contract's error for an SDK exception; never leaks the request or key."""

    message = f"{type(error).__name__}: {getattr(error, 'message', str(error))}"
    if isinstance(error, anthropic.APITimeoutError):
        return ProviderTimeoutError(message, provider=PROVIDER)
    if isinstance(error, anthropic.APIConnectionError):
        return ProviderUnavailableError(message, provider=PROVIDER)
    if isinstance(error, anthropic.CredentialsError):
        return ProviderAuthError(message, provider=PROVIDER)
    if isinstance(error, anthropic.APIStatusError):
        status = error.status_code
        if isinstance(error, anthropic.RateLimitError) or status == 429:
            return ProviderRateLimitError(
                message,
                provider=PROVIDER,
                status_code=status,
                retry_after_seconds=_retry_after(error),
            )
        if isinstance(error, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
            return ProviderAuthError(message, provider=PROVIDER, status_code=status)
        # 5xx, overloaded (529), and error events mid-stream (sent with status 200).
        if status >= 500 or status < 400:
            return ProviderUnavailableError(message, provider=PROVIDER, status_code=status)
        return ProviderRequestError(message, provider=PROVIDER, status_code=status)
    return ProviderUnavailableError(message, provider=PROVIDER)


class AnthropicProvider(LLMProvider):
    def __init__(
        self,
        client: anthropic.AsyncAnthropic | None = None,
        *,
        model: str = DEFAULT_MODEL,
        effort: Effort = "low",
        timeout_seconds: float = 60.0,
    ) -> None:
        self._client = client or anthropic.AsyncAnthropic(max_retries=0, timeout=timeout_seconds)
        self._model = model
        self._effort = effort

    @property
    def name(self) -> str:
        return PROVIDER

    @property
    def default_model(self) -> str:
        return self._model

    async def stream(self, request: CompletionRequest) -> AsyncIterator[StreamEvent]:
        params = build_params(request, model=self.model_for(request), effort=self._effort)
        started = time.monotonic()
        try:
            async with self._client.messages.stream(**params) as stream:
                async for text in stream.text_stream:
                    yield TextDelta(text=text)
                message = await stream.get_final_message()
                request_id = stream.request_id
        except anthropic.AnthropicError as error:
            raise translate_error(error) from error
        yield StreamEnd(
            response=parse_message(
                message,
                request_id=request_id,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        )
