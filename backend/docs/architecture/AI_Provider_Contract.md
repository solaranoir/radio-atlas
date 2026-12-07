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
| `template`, `template_hash` | The prompt template version and content hash the request was rendered from, for logs. Not sent to the model, and not part of the fingerprint |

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
`RADIO_ATLAS_AI_PROVIDER=anthropic`. Application code never calls it directly:
every call goes through the guard below, which enforces the daily budget.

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

## Guard: budget, retries, limits and checks

Story 2.3 (`app/ai/guard/`). AI features call `GuardedModel.complete(request,
visitor=..., regeneration_of=...)`, built by `get_guarded_model(settings)`,
and never a provider directly. They get a `CompletionResponse` or an
`AIUnavailableError`, never a provider error. The error's `reason` is one of
`budget_exhausted`, `rate_limited`, `provider_unavailable`, `output_rejected`,
`refused` or `misconfigured`. Its `user_message` is safe to show; `detail` is
for logs. On any of them the caller serves the cached story or a "story
unavailable" response (ADR-011).

Each call, in order:

1. **Rate limits.** Per visitor (default 10 calls an hour) and per story
   being regenerated (default 3 a day). Counted in memory: the API runs as
   one instance, and the stored budget is the hard cap if a restart forgets
   the counts. The API layer decides what identifies a visitor and hashes it.
2. **Price.** The model needs a known price in `app/ai/guard/pricing.py`
   (Claude Haiku 5.5: $0.10 in and $0.50 out per million tokens; cache reads
   0.1x and writes 1.25x of input). An unpriced model is refused as
   `misconfigured` before any call, so switching to an expensive model
   needs a deliberate price entry. `mock` and `recorded` are free.
3. **Budget.** Each attempt is charged its worst case before it is sent:
   the prompt at the cache-write price (estimated at 3 characters per token)
   plus all of `max_tokens` as output. The charge is one atomic statement on
   `ai_spend_days` that refuses it if the UTC day would pass
   `RADIO_ATLAS_AI_DAILY_BUDGET_USD` (default 2.00), so concurrent calls can't
   overspend together. After a successful attempt the charge is corrected to
   the real cost from token usage. A failed attempt keeps its worst-case
   charge, because what was billed is unknown; a crash mid-call does the
   same. Both err toward spending less.
4. **Timeouts.** Each attempt is limited to `RADIO_ATLAS_AI_TIMEOUT_SECONDS`
   (default 60), and all attempts and waits together to twice that.
5. **Retries.** Only retryable errors (timeouts, overload, 5xx, broken
   streams, 429) are retried, up to 3 attempts. Backoff doubles from 1 s
   (capped at 8 s) with jitter, or waits for `retry-after`; a `retry-after`
   over 30 s, or a wait past the deadline, ends the call. Credentials,
   unknown models and bad requests fail at once as `misconfigured`. Every
   attempt is charged.
6. **Output validation.** Refusals, answers cut off at `max_tokens`, empty
   or over-long answers, and structured answers that aren't valid JSON or
   lack required fields are rejected. A rejected answer is paid for but not
   retried: the same prompt mostly fails the same way.
7. **Safety checks.** Stories are public and built partly from public data
   (spot comments, station names) that could carry injected instructions.
   Text, including every string inside a structured answer, is rejected if
   it contains a link, HTML markup or script, an email address, or control
   characters. Callers can add their own checks per call (for example, that
   a story only cites evidence it was given).

### Logs

Story 10.1. Two kinds of structured (JSON) record. Neither ever includes
the prompt, the answer or the visitor:

- **`operation: ai_call`:** one record per attempt. It has the outcome
  (`completed`, `failed`, `rejected`, `budget_exhausted`), purpose,
  template, model, request id, tokens, provider latency and cost.
- **`operation: ai_request`:** one record per `GuardedModel.complete`
  call, whatever happened. It is logged at `INFO` when completed, `ERROR`
  when the budget refused it, and `WARNING` otherwise.

The `ai_request` fields:

| Field | Meaning |
| --- | --- |
| `outcome` | `completed`, or the `AIUnavailableError` reason (`rate_limited`, `budget_exhausted`, `output_rejected`, `refused`, `provider_unavailable`, `misconfigured`) |
| `purpose`, `template`, `template_hash` | The feature, and the prompt template version and content hash it was rendered from (for example `qso_story@1`) |
| `provider`, `model` | Who answered |
| `attempts` | Attempts made, retries included (0 when a rate limit stopped it first) |
| `input_tokens`, `output_tokens`, `cost_usd` | Totals over all attempts, including answers that were then rejected: they were paid for |
| `latency_ms` | The whole call as the caller saw it, waits between retries included |
| `provider_latency_ms` | Time spent in the provider's answers |
| `checks` | Each output check by name (`validate_output`, `safety_check`, `story_contract`, ...): `passed`, or why it rejected the answer. Checks after a rejection don't run, so they are absent |
| `follow_up`, `regeneration` | A revision within one request; a visitor asking for a new version of a story |
| `detail` | When not completed: what went wrong, for operators |

`CompletionRequest.template` and `template_hash` are set when a prompt is
rendered. Like `purpose`, they are not sent to the model and are not part
of the request fingerprint, so recorded responses stay valid.

Grounding (Story 4.3) is checked by the story service after the call. It
logs its own records: `QSO story revision requested` and
`QSO story ungrounded after revision`, with the problems found.

`ai_spend_days` has one row per UTC day: `spent_usd`, `attempt_count` and
`refused_count` (attempts refused by the budget). To see today's spend:
`SELECT * FROM ai_spend_days ORDER BY day DESC LIMIT 7;`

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

`tests/unit/ai/guard/` runs the guard with scripted providers and a fake
clock: spend and settlement, the budget (including concurrent calls and the
UTC day), backoff, `retry-after`, the deadline, hung attempts, permanent
failures, every output rejection, ordinary propagation text passing the
safety checks, rate limits and the settings. `tests/integration/ai/
test_spend_ledger.py` checks the stored budget on Postgres, including 20
concurrent charges never passing it.

## Usage and cost monitoring

Story 10.2, `app/ai/guard/usage.py`.

- **`ai_usage_days`** (migration `a4f9c2e7b3d8`): requests, failures,
  tokens and cost per UTC day.
  - **Features:** one row per feature (`kind = feature`, named by request
    `purpose`), recorded by the guard for every call.
  - **Endpoints:** one row per AI endpoint (`kind = endpoint`, e.g.
    `POST /qso-stories/{story_id}/flags`), counted by middleware.
  - **Failures:** server errors count as failures. 503 doesn't, because it
    means stories are deliberately off.
  - Recording never breaks a call: errors are logged and swallowed.
- **`GET /health/ai`:**
  - today's spend against `RADIO_ATLAS_AI_DAILY_BUDGET_USD` (default $2),
    with attempts charged and calls refused;
  - today's usage per feature and per endpoint;
  - spend and requests for the last 7 days;
  - alerts, and a status: `ok`, `warning`, `exhausted` or `disabled`.
- **Alerts** are log records with an `alert` field, for a log drain or a
  Render log search to match:
  - `budget_warning` (WARNING): once a day, when spend passes 80% of the
    budget;
  - `usage_spike` (ERROR): once a day per name, when requests reach at
    least 50 and more than 3 times the median of the previous 7 days;
  - a budget refusal is logged at ERROR by the `ai_request` record (10.1).
