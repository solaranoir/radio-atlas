# AI Provider Contract

Phase 4 Story 2.1 puts every model call behind one interface, so AI features
do not depend on a particular model vendor (ADR-003). This document is the
contract for `app/ai/providers/`. Story 2.2 adds the Anthropic adapter, and
Story 2.3 adds retries, timeouts, output checks, rate limits and the daily
budget around it (ADR-011).

## Decision record

Features build a `CompletionRequest` and call `LLMProvider.complete` or
`LLMProvider.stream`. They never import a vendor SDK, and vendor exceptions
never reach them.

Alternatives considered:

- **Call the vendor SDK from features.** Least code now, but every feature
  and test would depend on one vendor, and nothing could enforce
  `max_tokens` or record cost in one place.
- **A general-purpose LLM framework.** Brings tools, agents and many vendors
  that Phase 4 does not use, plus a large dependency on the 512 MB worker.
  The contract here is small and covers what QSO Stories need.

## Interface

| Member | Meaning |
| --- | --- |
| `name` | Unique provider name, stored with each story (`anthropic`, `mock`, `recorded`) |
| `default_model` | The model used when a request does not name one |
| `stream(request)` | Text deltas as they are generated, then exactly one `StreamEnd` |
| `complete(request)` | The whole response; by default collected from `stream` |

`collect(stream)` returns a stream's final response, and checks that the
deltas add up to the final text.

## Requests

| Field | Meaning |
| --- | --- |
| `system` | Instructions |
| `messages` | The conversation; at least one, the first from the user |
| `max_tokens` | Required, 1–32,000. Every call is bounded (ADR-011) |
| `stop_sequences` | Optional |
| `model` | Optional override of the provider's default |
| `json_schema` | Optional: asks for output matching a JSON Schema. Callers still validate the result |
| `purpose` | The feature making the call, for logs and cost reports (for example `qso_story`). Not sent to the model |

There is no `temperature`. Claude Haiku 5.5 rejects non-default values, and newer API versions reject the field on every model, so prompts steer the output instead.

`fingerprint()` is a SHA-256 over everything sent to the model, which leaves
out `purpose`. Recorded responses are keyed by it.

## Responses

| Field | Meaning |
| --- | --- |
| `text` | The generated text |
| `model`, `provider` | What actually answered |
| `stop_reason` | `end_turn`, `max_tokens` (`truncated` is true), `stop_sequence`, `refusal` (`refused` is true), or `other` |
| `usage` | Input, output, cache-read and cache-write tokens: the basis of cost tracking |
| `request_id` | The provider's id for the call |
| `latency_ms` | Time taken |

A truncated or refused response is a result, not an error. The caller
decides what to do with it, for example to show "story unavailable".

## Streaming

A stream yields `TextDelta(text)` events and ends with
`StreamEnd(response)`, which carries the full text and usage. A stream that
fails part-way raises a `ProviderError` after some deltas. Callers must
discard the partial text and must not store it.

## Errors

| Error | Retryable | When |
| --- | --- | --- |
| `ProviderTimeoutError` | Yes | No answer in time |
| `ProviderUnavailableError` | Yes | Overloaded, a server error, a network failure, or a malformed stream |
| `ProviderRateLimitError` | Yes, after `retry_after_seconds` if given | The provider's rate limit |
| `ProviderAuthError` | No | Missing or rejected credentials |
| `ProviderRequestError` | No | The request was rejected, or a recording is missing |

Each error carries `provider` and, where there is one, the HTTP
`status_code`. Story 2.3 retries only errors marked retryable, and counts
each retry against the budget.

## Providers that cost nothing

`RADIO_ATLAS_AI_PROVIDER` selects the provider. It defaults to `mock` in
every environment, so a real provider is always an explicit choice.

| Provider | Use |
| --- | --- |
| `MockLLMProvider` | Development, CI and load tests. Returns hand-written responses in order, then text from a responder function. The default text is a marked placeholder such as `[mock qso_story response 1a2b3c4d]`, so it cannot be mistaken for a story. Scripts can raise errors or break a stream part-way (`BrokenStream`). Plain text is cut at stop sequences and `max_tokens` the way a model's would be. It records every request it receives |
| `RecordedLLMProvider` | Replays real responses saved as `<fingerprint>.json`. Recordings are made once, in the end-of-phase paid run (#239), with `record()`. A request with no recording raises `ProviderRequestError`, so a changed prompt fails a test instead of passing unnoticed |

Both stream in small pieces and estimate token usage at four characters a
token, so streaming, parsing and cost code runs as it will against a real
model.

## Anthropic provider

Story 2.2 (`app/ai/providers/anthropic.py`) calls Claude through the official
`anthropic` Python SDK, capped below version 2. It is used only when
`RADIO_ATLAS_AI_PROVIDER=anthropic`. **Don't enable it in production until
Story 2.3's daily budget is in place (ADR-011).**

| Setting | Default | Meaning |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | none | The API key, read by the SDK |
| `RADIO_ATLAS_AI_MODEL` | `claude-haiku-5-5` | Used when a request names no model |
| `RADIO_ATLAS_AI_EFFORT` | `low` | `low`, `medium` or `high`. Claude Haiku 5.5 always thinks, and thinking tokens are billed as output and count toward `max_tokens` |
| `RADIO_ATLAS_AI_TIMEOUT_SECONDS` | `60` | Per request |

Requests:

- `max_tokens`, `system`, `messages` and `stop_sequences` are passed through.
- Effort goes in `output_config.effort`, and a request's `json_schema` goes in `output_config.format` (structured output).
- A request ending in an assistant message is refused with `ProviderRequestError` before any call, because Haiku 5.5 rejects prefill with a 400.

Responses:

- Requests are streamed, and `complete()` collects the stream.
- Only text blocks become the response text; thinking is dropped.
- Usage includes cache reads and writes. `request_id` is Anthropic's `request-id`.
- Stop reasons map to the contract: `model_context_window_exceeded` becomes `max_tokens` (the output is incomplete), and `tool_use` and `pause_turn` become `other`.

The SDK's own retries are off (`max_retries=0`). Story 2.3 does the
retrying, so that every attempt counts against the daily budget.

Errors:

| From the API | Contract error |
| --- | --- |
| Timeout | `ProviderTimeoutError` |
| Connection failure, 5xx, 529 overloaded, an error event mid-stream | `ProviderUnavailableError` |
| 429 | `ProviderRateLimitError`, with `retry-after` |
| 401, 403, missing credentials | `ProviderAuthError` |
| Other 4xx (bad request, unknown model, too large) | `ProviderRequestError` |

Error messages carry the API's error type and message, never the request
or the key.

## Tests

`tests/unit/ai/providers/test_providers.py` covers request validation,
fingerprints, response flags, which errors can be retried, the mock's
ordering, stop sequences, truncation, scripted errors and broken streams,
stream collection, recording and replay, and the provider setting. `tests/unit/ai/providers/test_anthropic.py` runs the adapter on the real SDK
over a fake HTTP transport with hand-written server-sent events, so it needs
no key and costs nothing. It covers the request on the wire, dropping
thinking, usage, structured output, stop reasons, every error mapping, an
error mid-stream, network failures, and that the SDK makes exactly one
attempt. The live API test is Story 2.4, deferred to the paid run in #239.
