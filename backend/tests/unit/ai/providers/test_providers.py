from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.ai.providers.base import LLMProvider, collect
from app.ai.providers.contracts import (
    CompletionRequest,
    CompletionResponse,
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderRequestError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    StreamEnd,
    StreamEvent,
    TextDelta,
    TokenUsage,
)
from app.ai.providers.factory import get_llm_provider
from app.ai.providers.mock import (
    MOCK_MODEL,
    BrokenStream,
    MockLLMProvider,
    RecordedLLMProvider,
    estimate_tokens,
)
from app.config import Settings


def request(**overrides: Any) -> CompletionRequest:
    data: dict[str, Any] = {
        "system": "You explain radio propagation from the evidence given.",
        "messages": [{"role": "user", "content": "Explain the 20m opening."}],
        "max_tokens": 500,
        "purpose": "qso_story",
    }
    data.update(overrides)
    return CompletionRequest.model_validate(data)


def response(text: str = "A story.", **overrides: Any) -> CompletionResponse:
    data: dict[str, Any] = {
        "text": text,
        "model": "claude-haiku-5-5",
        "provider": "anthropic",
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 6000, "output_tokens": 1500},
        "request_id": "req_123",
    }
    data.update(overrides)
    return CompletionResponse.model_validate(data)


async def events(provider: LLMProvider, req: CompletionRequest) -> list[StreamEvent]:
    return [event async for event in provider.stream(req)]


# Contracts


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"max_tokens": 0}, "greater than 0"),
        ({"max_tokens": 64_000}, "less than or equal"),
        ({"messages": []}, "at least 1"),
        ({"messages": [{"role": "assistant", "content": "Hi"}]}, "first message"),
        ({"messages": [{"role": "user", "content": ""}]}, "at least 1"),
        ({"temperature": 1.5}, "less than or equal"),
        ({"tools": []}, "Extra inputs"),
    ],
)
def test_invalid_requests_are_rejected(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        request(**overrides)


def test_max_tokens_is_required() -> None:
    with pytest.raises(ValidationError, match="max_tokens"):
        CompletionRequest.model_validate({"messages": [{"role": "user", "content": "Hi"}]})


def test_fingerprint_covers_what_the_model_sees() -> None:
    base = request()

    assert base.fingerprint() == request().fingerprint()
    # The purpose is a label for logs, not part of the prompt.
    assert request(purpose="forecast").fingerprint() == base.fingerprint()
    assert request(max_tokens=400).fingerprint() != base.fingerprint()
    assert request(system="Be brief.").fingerprint() != base.fingerprint()
    assert request(model="other").fingerprint() != base.fingerprint()


def test_response_flags_and_usage() -> None:
    usage = TokenUsage(input_tokens=10, output_tokens=5, cache_read_input_tokens=100)

    assert usage.total_tokens == 115
    assert response(stop_reason="max_tokens").truncated
    assert response(stop_reason="refusal").refused
    assert not response().truncated and not response().refused


def test_errors_say_whether_to_retry() -> None:
    retryable = [
        ProviderTimeoutError("slow", provider="p"),
        ProviderUnavailableError("overloaded", provider="p", status_code=529),
        ProviderRateLimitError("busy", provider="p", retry_after_seconds=2.0),
    ]
    final = [
        ProviderAuthError("bad key", provider="p", status_code=401),
        ProviderRequestError("too long", provider="p", status_code=400),
    ]

    assert all(error.retryable for error in retryable)
    assert not any(error.retryable for error in final)
    limited = retryable[2]
    assert isinstance(limited, ProviderRateLimitError)
    assert limited.retry_after_seconds == 2.0
    assert limited.status_code == 429


# Mock provider


async def test_mock_streams_then_ends_with_the_full_response() -> None:
    provider = MockLLMProvider(["The 20m band opened to Europe at 14:00 UTC."], chunk_size=10)

    stream = await events(provider, request())

    deltas = [event.text for event in stream if isinstance(event, TextDelta)]
    assert len(deltas) == 5
    assert isinstance(stream[-1], StreamEnd)
    final = stream[-1].response
    assert "".join(deltas) == final.text
    assert final.provider == "mock" and final.model == MOCK_MODEL
    assert final.usage.output_tokens == estimate_tokens(final.text)
    assert final.usage.input_tokens > 0
    assert provider.requests == [request()]


async def test_mock_responses_are_used_in_order_then_the_responder() -> None:
    provider = MockLLMProvider(["first", response("second")], responder=lambda req: "fallback")

    texts = [(await provider.complete(request())).text for _ in range(3)]

    assert texts == ["first", "second", "fallback"]
    assert provider.remaining == 0


async def test_mock_default_text_is_a_marked_placeholder() -> None:
    result = await MockLLMProvider().complete(request())

    assert result.text.startswith("[mock qso_story response ")


async def test_mock_honours_model_stop_sequences_and_max_tokens() -> None:
    provider = MockLLMProvider(["Story text.\n---\nNotes", "x" * 100])

    stopped = await provider.complete(request(stop_sequences=["---"], model="claude-haiku-5-5"))
    truncated = await provider.complete(request(max_tokens=10))

    assert stopped.text == "Story text.\n" and stopped.stop_reason == "stop_sequence"
    assert stopped.model == "claude-haiku-5-5"
    assert truncated.truncated and len(truncated.text) == 40


async def test_mock_raises_scripted_errors() -> None:
    provider = MockLLMProvider([ProviderRateLimitError("busy", provider="mock"), "ok"])

    with pytest.raises(ProviderRateLimitError):
        await provider.complete(request())
    assert (await provider.complete(request())).text == "ok"


async def test_a_broken_stream_yields_text_then_fails() -> None:
    error = ProviderUnavailableError("connection reset", provider="mock")
    provider = MockLLMProvider([BrokenStream("The band opened", error)], chunk_size=5)

    received: list[str] = []
    with pytest.raises(ProviderUnavailableError):
        async for event in provider.stream(request()):
            assert isinstance(event, TextDelta)
            received.append(event.text)

    assert "".join(received) == "The band opened"


# collect


async def _stream(*items: StreamEvent) -> Any:
    for item in items:
        yield item


async def test_collect_checks_the_stream() -> None:
    final = response("ab")

    assert (
        await collect(
            _stream(TextDelta(text="a"), TextDelta(text="b"), StreamEnd(response=final)),
            provider="p",
        )
        == final
    )
    with pytest.raises(ProviderUnavailableError, match="do not match"):
        await collect(_stream(TextDelta(text="a"), StreamEnd(response=final)), provider="p")
    with pytest.raises(ProviderUnavailableError, match="without a final response"):
        await collect(_stream(TextDelta(text="a")), provider="p")


# Recorded provider


async def test_recorded_provider_replays_saved_responses(tmp_path: Path) -> None:
    provider = RecordedLLMProvider(tmp_path)
    saved = response("A recorded story.")

    path = provider.record(request(), saved)
    replayed = await provider.complete(request())

    assert path.name == f"{request().fingerprint()}.json"
    assert replayed == saved
    with pytest.raises(ProviderRequestError, match="no recorded response"):
        await provider.complete(request(system="A changed prompt."))


def test_recorded_misses_are_not_retried(tmp_path: Path) -> None:
    error: ProviderError = ProviderRequestError("missing", provider="recorded")

    assert not error.retryable


# Factory


def test_factory_defaults_to_the_free_mock() -> None:
    settings = Settings(radio_atlas_database_url="postgresql://unused/db")

    assert settings.radio_atlas_ai_provider == "mock"
    assert isinstance(get_llm_provider(settings), MockLLMProvider)
    with pytest.raises(ValidationError):
        Settings(radio_atlas_database_url="postgresql://unused/db", radio_atlas_ai_provider="other")
