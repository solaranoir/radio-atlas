"""Providers that cost nothing: for development, CI and load tests (ADR-011).

- ``MockLLMProvider`` returns hand-written responses, in order or from a
  function, and can script failures, truncation and broken streams.
- ``RecordedLLMProvider`` replays real responses saved to disk, keyed by the
  request's fingerprint. Recordings come from the one approved paid run per
  phase (#239), so later tests check real output without paying again.

Both stream text in small pieces and report token usage estimated at four
characters a token, so code that streams, parses or counts cost runs the
same way it will against a real model.
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from app.ai.providers.base import LLMProvider
from app.ai.providers.contracts import (
    CompletionRequest,
    CompletionResponse,
    ProviderError,
    ProviderRequestError,
    StopReason,
    StreamEnd,
    StreamEvent,
    TextDelta,
    TokenUsage,
)

MOCK_MODEL = "mock-model"
CHARS_PER_TOKEN = 4


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def estimate_input_tokens(request: CompletionRequest) -> int:
    return estimate_tokens(request.system) + sum(
        estimate_tokens(message.content) for message in request.messages
    )


@dataclass(frozen=True)
class BrokenStream:
    """Stream ``text``, then fail with ``error``: a connection lost mid-answer."""

    text: str
    error: ProviderError


Scripted = str | CompletionResponse | ProviderError | BrokenStream


def default_responder(request: CompletionRequest) -> str:
    """A recognisable placeholder, so mock output is never mistaken for a story."""

    return f"[mock {request.purpose} response {request.fingerprint()[:8]}]"


def _chunks(text: str, size: int) -> Iterable[str]:
    for start in range(0, len(text), size):
        yield text[start : start + size]


class MockLLMProvider(LLMProvider):
    """Hand-written responses; records every request it receives.

    ``responses`` are used in order: a string becomes a normal completion
    (cut at a stop sequence or at ``max_tokens``, as a model would be), a
    ``CompletionResponse`` is returned as given, a ``ProviderError`` is
    raised and a ``BrokenStream`` fails part-way. Once they run out,
    ``responder`` writes the text.
    """

    def __init__(
        self,
        responses: Iterable[Scripted] = (),
        *,
        responder: Callable[[CompletionRequest], str] = default_responder,
        model: str = MOCK_MODEL,
        name: str = "mock",
        chunk_size: int = 16,
    ) -> None:
        self._responses: deque[Scripted] = deque(responses)
        self._responder = responder
        self._model = model
        self._name = name
        self._chunk_size = chunk_size
        self.requests: list[CompletionRequest] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def default_model(self) -> str:
        return self._model

    @property
    def remaining(self) -> int:
        """Scripted responses not yet used."""

        return len(self._responses)

    async def stream(self, request: CompletionRequest) -> AsyncIterator[StreamEvent]:
        self.requests.append(request)
        started = time.monotonic()
        scripted = self._responses.popleft() if self._responses else None
        if isinstance(scripted, ProviderError):
            raise scripted
        if isinstance(scripted, BrokenStream):
            for chunk in _chunks(scripted.text, self._chunk_size):
                yield TextDelta(text=chunk)
            raise scripted.error
        if isinstance(scripted, CompletionResponse):
            response = scripted
        else:
            text = scripted if scripted is not None else self._responder(request)
            response = self._complete(request, text, started)
        for chunk in _chunks(response.text, self._chunk_size):
            yield TextDelta(text=chunk)
        yield StreamEnd(response=response)

    def _complete(
        self, request: CompletionRequest, text: str, started: float
    ) -> CompletionResponse:
        stop_reason: StopReason = "end_turn"
        for sequence in request.stop_sequences:
            index = text.find(sequence)
            if index != -1:
                text, stop_reason = text[:index], "stop_sequence"
        limit = request.max_tokens * CHARS_PER_TOKEN
        if len(text) > limit:
            text, stop_reason = text[:limit], "max_tokens"
        return CompletionResponse(
            text=text,
            model=self.model_for(request),
            provider=self.name,
            stop_reason=stop_reason,
            usage=TokenUsage(
                input_tokens=estimate_input_tokens(request),
                output_tokens=estimate_tokens(text),
            ),
            request_id=f"mock-{len(self.requests)}",
            latency_ms=int((time.monotonic() - started) * 1000),
        )


class RecordedLLMProvider(LLMProvider):
    """Replays responses saved as ``<request fingerprint>.json`` in ``directory``.

    A request with no recording raises ``ProviderRequestError`` rather than
    inventing an answer, so a changed prompt shows up as a test failure.
    """

    def __init__(self, directory: Path, *, model: str = MOCK_MODEL, chunk_size: int = 16) -> None:
        self._directory = directory
        self._model = model
        self._chunk_size = chunk_size

    @property
    def name(self) -> str:
        return "recorded"

    @property
    def default_model(self) -> str:
        return self._model

    def path_for(self, request: CompletionRequest) -> Path:
        return self._directory / f"{request.fingerprint()}.json"

    def record(self, request: CompletionRequest, response: CompletionResponse) -> Path:
        """Save a real response so tests can replay it."""

        path = self.path_for(request)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(response.model_dump_json(indent=2) + "\n")
        return path

    async def stream(self, request: CompletionRequest) -> AsyncIterator[StreamEvent]:
        path = self.path_for(request)
        if not path.exists():
            raise ProviderRequestError(
                f"no recorded response for request {request.fingerprint()[:12]} "
                f"({request.purpose}) in {self._directory}",
                provider=self.name,
            )
        response = CompletionResponse.model_validate_json(path.read_text())
        for chunk in _chunks(response.text, self._chunk_size):
            yield TextDelta(text=chunk)
        yield StreamEnd(response=response)
