"""The Anthropic adapter against the real SDK over a fake HTTP transport.

No network and no API key: every response here is written by hand in the
Messages API's server-sent event format, so these tests cost nothing
(ADR-011). The live API test is Story 2.4, deferred to #239.
"""

import json
from collections.abc import Callable
from typing import Any

import anthropic
import httpx2
import pytest

from app.ai.providers.anthropic import AnthropicProvider, build_params
from app.ai.providers.contracts import (
    CompletionRequest,
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderRequestError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    StreamEnd,
    TextDelta,
)
from app.ai.providers.factory import get_llm_provider
from app.config import Settings

SCHEMA = {
    "type": "object",
    "properties": {"story": {"type": "string"}},
    "required": ["story"],
    "additionalProperties": False,
}


def request(**overrides: Any) -> CompletionRequest:
    data: dict[str, Any] = {
        "system": "Explain propagation from the evidence only.",
        "messages": [{"role": "user", "content": "Explain the 20m opening."}],
        "max_tokens": 1500,
        "purpose": "qso_story",
    }
    data.update(overrides)
    return CompletionRequest.model_validate(data)


def sse(*events: dict[str, Any]) -> bytes:
    return "".join(
        f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events
    ).encode()


def message_events(
    *texts: str,
    stop_reason: str = "end_turn",
    thinking: str | None = "Check the evidence first.",
    usage: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    start_usage = {"input_tokens": 6000, "output_tokens": 1, **(usage or {})}
    events: list[dict[str, Any]] = [
        {
            "type": "message_start",
            "message": {
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "model": "claude-haiku-5-5",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": start_usage,
            },
        }
    ]
    index = 0
    if thinking is not None:
        events += [
            {
                "type": "content_block_start",
                "index": index,
                "content_block": {"type": "thinking", "thinking": "", "signature": ""},
            },
            {
                "type": "content_block_delta",
                "index": index,
                "delta": {"type": "thinking_delta", "thinking": thinking},
            },
            {
                "type": "content_block_delta",
                "index": index,
                "delta": {"type": "signature_delta", "signature": "sig"},
            },
            {"type": "content_block_stop", "index": index},
        ]
        index += 1
    events.append(
        {
            "type": "content_block_start",
            "index": index,
            "content_block": {"type": "text", "text": ""},
        }
    )
    for text in texts:
        events.append(
            {
                "type": "content_block_delta",
                "index": index,
                "delta": {"type": "text_delta", "text": text},
            }
        )
    events += [
        {"type": "content_block_stop", "index": index},
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": 1500},
        },
        {"type": "message_stop"},
    ]
    return events


class Recorder:
    """A fake Messages API that records each request it receives."""

    def __init__(self, respond: Callable[[httpx2.Request], httpx2.Response]) -> None:
        self.respond = respond
        self.requests: list[httpx2.Request] = []

    def __call__(self, http_request: httpx2.Request) -> httpx2.Response:
        self.requests.append(http_request)
        return self.respond(http_request)

    @property
    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(http_request.content) for http_request in self.requests]


def streaming(events: list[dict[str, Any]], status: int = 200) -> Callable[..., httpx2.Response]:
    return lambda _: httpx2.Response(
        status,
        headers={"content-type": "text/event-stream", "request-id": "req_test123"},
        content=sse(*events),
    )


def failing(status: int, error_type: str, headers: dict[str, str] | None = None) -> Any:
    return lambda _: httpx2.Response(
        status,
        headers={"request-id": "req_err", **(headers or {})},
        json={"type": "error", "error": {"type": error_type, "message": "test failure"}},
    )


def provider(
    respond: Callable[[httpx2.Request], httpx2.Response],
) -> tuple[AnthropicProvider, Recorder]:
    recorder = Recorder(respond)
    client = anthropic.AsyncAnthropic(
        api_key="test-key",
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(recorder)),
    )
    return AnthropicProvider(client), recorder


# Request construction


def test_params_for_a_story_request() -> None:
    params = build_params(
        request(stop_sequences=["</story>"], json_schema=SCHEMA),
        model="claude-haiku-5-5",
        effort="low",
    )

    assert params == {
        "model": "claude-haiku-5-5",
        "max_tokens": 1500,
        "system": "Explain propagation from the evidence only.",
        "messages": [{"role": "user", "content": "Explain the 20m opening."}],
        "stop_sequences": ["</story>"],
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
    }


def test_params_leave_out_empty_options() -> None:
    params = build_params(request(system=""), model="m", effort="medium")

    assert "system" not in params and "stop_sequences" not in params
    assert params["output_config"] == {"effort": "medium"}


async def test_prefill_is_refused_before_any_call() -> None:
    adapter, recorder = provider(streaming(message_events("x")))
    prefill = request(
        messages=[
            {"role": "user", "content": "Explain."},
            {"role": "assistant", "content": "{"},
        ]
    )

    with pytest.raises(ProviderRequestError, match="prefill"):
        await adapter.complete(prefill)
    assert recorder.requests == []


async def test_the_request_on_the_wire() -> None:
    adapter, recorder = provider(streaming(message_events("Done.")))

    await adapter.complete(request(model="claude-haiku-5-5-override"))

    [sent] = recorder.requests
    [body] = recorder.bodies
    assert sent.url.path == "/v1/messages"
    assert sent.headers["x-api-key"] == "test-key"
    assert body["stream"] is True
    assert body["model"] == "claude-haiku-5-5-override"
    assert body["max_tokens"] == 1500
    assert "temperature" not in body


# Responses and streaming


async def test_stream_yields_text_and_drops_thinking() -> None:
    adapter, _ = provider(
        streaming(
            message_events(
                "The 20m band ", "opened to Europe.", usage={"cache_read_input_tokens": 4000}
            )
        )
    )

    events = [event async for event in adapter.stream(request())]

    deltas = [event.text for event in events if isinstance(event, TextDelta)]
    assert deltas == ["The 20m band ", "opened to Europe."]
    assert isinstance(events[-1], StreamEnd)
    response = events[-1].response
    assert response.text == "The 20m band opened to Europe."
    assert "evidence first" not in response.text
    assert response.provider == "anthropic" and response.model == "claude-haiku-5-5"
    assert response.stop_reason == "end_turn"
    assert response.request_id == "req_test123"
    assert response.usage.input_tokens == 6000
    assert response.usage.output_tokens == 1500
    assert response.usage.cache_read_input_tokens == 4000
    assert response.usage.cache_creation_input_tokens == 0


async def test_structured_output_arrives_as_json_text() -> None:
    adapter, recorder = provider(streaming(message_events('{"story": ', '"A 20m opening."}')))

    response = await adapter.complete(request(json_schema=SCHEMA))

    assert json.loads(response.text) == {"story": "A 20m opening."}
    assert recorder.bodies[0]["output_config"]["format"]["schema"] == SCHEMA


@pytest.mark.parametrize(
    ("api_reason", "contract_reason"),
    [
        ("max_tokens", "max_tokens"),
        ("model_context_window_exceeded", "max_tokens"),
        ("stop_sequence", "stop_sequence"),
        ("refusal", "refusal"),
        ("tool_use", "other"),
        ("pause_turn", "other"),
    ],
)
async def test_stop_reasons(api_reason: str, contract_reason: str) -> None:
    adapter, _ = provider(streaming(message_events("Partial", stop_reason=api_reason)))

    response = await adapter.complete(request())

    assert response.stop_reason == contract_reason


# Errors


@pytest.mark.parametrize(
    ("status", "error_type", "expected", "retryable"),
    [
        (429, "rate_limit_error", ProviderRateLimitError, True),
        (529, "overloaded_error", ProviderUnavailableError, True),
        (500, "api_error", ProviderUnavailableError, True),
        (503, "api_error", ProviderUnavailableError, True),
        (401, "authentication_error", ProviderAuthError, False),
        (403, "permission_error", ProviderAuthError, False),
        (400, "invalid_request_error", ProviderRequestError, False),
        (404, "not_found_error", ProviderRequestError, False),
        (413, "request_too_large", ProviderRequestError, False),
    ],
)
async def test_http_errors_become_provider_errors(
    status: int, error_type: str, expected: type[Exception], retryable: bool
) -> None:
    adapter, recorder = provider(failing(status, error_type))

    with pytest.raises(expected) as raised:
        await adapter.complete(request())

    error = raised.value
    assert isinstance(error, ProviderError)
    assert error.retryable is retryable
    assert error.status_code == status
    assert error.provider == "anthropic"
    assert "test-key" not in str(error)
    # The SDK does not retry: Story 2.3 does, counting each attempt.
    assert len(recorder.requests) == 1


async def test_rate_limits_carry_retry_after() -> None:
    adapter, _ = provider(failing(429, "rate_limit_error", {"retry-after": "12"}))

    with pytest.raises(ProviderRateLimitError) as raised:
        await adapter.complete(request())

    assert raised.value.retry_after_seconds == 12.0


async def test_an_error_event_mid_stream_is_retryable() -> None:
    events = message_events("The band ")[:-3] + [
        {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
    ]
    adapter, _ = provider(streaming(events))

    received: list[str] = []
    with pytest.raises(ProviderUnavailableError) as raised:
        async for event in adapter.stream(request()):
            assert isinstance(event, TextDelta)
            received.append(event.text)

    assert received == ["The band "]
    assert raised.value.retryable


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (httpx2.ReadTimeout("slow"), ProviderTimeoutError),
        (httpx2.ConnectError("refused"), ProviderUnavailableError),
    ],
)
async def test_network_failures(failure: Exception, expected: type[Exception]) -> None:
    def respond(_: httpx2.Request) -> httpx2.Response:
        raise failure

    adapter, _ = provider(respond)

    with pytest.raises(expected):
        await adapter.complete(request())


# Settings


def test_factory_builds_the_anthropic_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    settings = Settings(
        radio_atlas_database_url="postgresql://unused/db",
        radio_atlas_ai_provider="anthropic",
        radio_atlas_ai_effort="medium",
    )

    built = get_llm_provider(settings)

    assert isinstance(built, AnthropicProvider)
    assert built.default_model == "claude-haiku-5-5"
    assert built._client.max_retries == 0


def test_ai_settings_default_to_free_and_cheap() -> None:
    settings = Settings(radio_atlas_database_url="postgresql://unused/db")

    assert settings.radio_atlas_ai_provider == "mock"
    assert settings.radio_atlas_ai_model == "claude-haiku-5-5"
    assert settings.radio_atlas_ai_effort == "low"
