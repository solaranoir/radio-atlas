"""The interface every model provider implements (Phase 4 Story 2.1)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator

from app.ai.providers.contracts import (
    CompletionRequest,
    CompletionResponse,
    ProviderUnavailableError,
    StreamEnd,
    StreamEvent,
    TextDelta,
)


class LLMProvider(ABC):
    """A source of model completions.

    Implement ``stream``; ``complete`` collects it by default, and adapters
    with a cheaper non-streaming call may override it. Both raise
    ``ProviderError`` subclasses on failure, never vendor exceptions.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique provider name, for logs and stored stories (for example ``anthropic``)."""

    @property
    @abstractmethod
    def default_model(self) -> str:
        """The model used when a request does not name one."""

    @abstractmethod
    def stream(self, request: CompletionRequest) -> AsyncIterator[StreamEvent]:
        """Text deltas as they are generated, then exactly one ``StreamEnd``."""

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        return await collect(self.stream(request), provider=self.name)

    def model_for(self, request: CompletionRequest) -> str:
        return request.model or self.default_model


async def collect(events: AsyncIterator[StreamEvent], *, provider: str) -> CompletionResponse:
    """The final response of a stream; checks that the deltas add up to its text."""

    parts: list[str] = []
    async for event in events:
        if isinstance(event, TextDelta):
            parts.append(event.text)
        elif isinstance(event, StreamEnd):
            if "".join(parts) != event.response.text:
                raise ProviderUnavailableError(
                    "stream deltas do not match the final text", provider=provider
                )
            return event.response
    raise ProviderUnavailableError("stream ended without a final response", provider=provider)
