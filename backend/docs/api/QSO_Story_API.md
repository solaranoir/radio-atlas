# QSO Story API

Phase 4 Story 4.4. QSO Stories explain one radio event in a headline and
three cited sections, written by Claude from the event's evidence. The
story itself is described in the
[QSO Story Contract](../architecture/QSO_Story_Contract.md).

Stories are **off by default**: see [Configuration](#configuration).

## Request a story

```http
POST /api/v1/qso-stories
```

Give exactly one of:

- `anomaly_id`: a stored anomaly. Its window, band and mode (or station)
  come from the anomaly, so stories for one anomaly are shared by everyone.
- `subject`: an explicit event.

| Field | Type | Notes |
| --- | --- | --- |
| `subject.type` | `window` or `path` | A time window, or signals from `sender` heard by `receiver` |
| `subject.start_time`, `subject.end_time` | ISO 8601 with a timezone | Start before end; at most 7 days; the window must have ended |
| `subject.band`, `subject.mode`, `subject.callsign` | Optional strings | Narrow the window |
| `subject.sender`, `subject.receiver` | Strings | Required for `path` |
| `regenerate` | Boolean, default `false` | Ask for a new story even if one is stored |

Query parameter `expand=evidence` adds each evidence item's full detail
(below).

```json
{
  "subject": {
    "type": "window",
    "start_time": "2026-11-20T14:00:00Z",
    "end_time": "2026-11-20T15:00:00Z",
    "band": "20m",
    "mode": "FT8"
  }
}
```

### Response

Always `200` unless the anomaly doesn't exist (`404`), the request is
invalid (`422`), or stories are switched off (`503`). `status` says what was
served:

| `status` | `story` | `evidence` |
| --- | --- | --- |
| `generated` | A new story, made for this request | `null` |
| `cached` | The stored story for this event, prompt version and model | `null` |
| `previous` | No new story could be had; the newest stored story for the event | `null` |
| `unavailable` | `null` | The evidence on its own, with `gaps`, for the Observed Evidence panel |

For `previous` and `unavailable`, `reason` and `message` say why (`message`
is written for visitors). The reasons are listed in the
[contract](../architecture/QSO_Story_Contract.md#fallbacks). When waiting
would help (rate limits), `retry_after_seconds` and a `Retry-After` header
are set.

```json
{
  "status": "generated",
  "story": {
    "id": "8d2c6e1a-0b7f-4c1e-9a43-5f6e2d1c7b90",
    "subject": {"type": "window", "start_time": "2026-11-20T14:00:00Z", "end_time": "2026-11-20T15:00:00Z", "band": "20m", "mode": "FT8"},
    "headline": "A geomagnetic storm reshaped 20m FT8 activity",
    "sections": [
      {
        "kind": "explanation",
        "text": "Kp reached 7 at 14:40 UTC. A storm this strong likely changed paths.",
        "citations": ["ev_ef5988c34a0e1719", "ev_16ae783780bd2592"],
        "sentences": [
          {"text": "Kp reached 7 at 14:40 UTC.", "citations": ["ev_ef5988c34a0e1719"]},
          {"text": "A storm this strong likely changed paths.", "citations": ["ev_ef5988c34a0e1719", "ev_16ae783780bd2592"]}
        ]
      }
    ],
    "confidence": "high",
    "enough_evidence": true,
    "limitations": "The evidence does not show which paths changed.",
    "template": "qso_story@1",
    "model": "claude-haiku-5-5",
    "generated_at": "2026-12-06T15:00:00Z",
    "evidence": [
      {"id": "ev_16ae783780bd2592", "kind": "band_activity", "statement": "20m FT8 had 41,230 reports from 1,812 senders, 14:00-15:00 UTC.", "confidence": "high", "detail": null}
    ],
    "gaps": []
  },
  "evidence": null,
  "gaps": null,
  "reason": null,
  "message": null,
  "retry_after_seconds": null
}
```

(Shortened: a story always has three sections, `observation`,
`explanation` and `context`.)

- Citations are evidence ids from `story.evidence`. `sentences` tags each
  sentence with the evidence that supports it, for citation markers.
- ADR-004 asks the UI to keep AI text visually separate from measured
  evidence and to show `confidence`.

## Read a story

```http
GET /api/v1/qso-stories/{id}
```

Returns the `story` object above, or `404` with `qso_story_not_found`.
Reading never calls the model. `expand=evidence` works here too.

## Flag a story

```http
POST /api/v1/qso-stories/{id}/flags
```

```json
{"category": "wrong", "comment": "Kp was 2 all day, so it wasn't a storm."}
```

`category` is one of `wrong`, `unclear`, `not_useful`, `offensive` or
`other`. `comment` is optional, at most 500 characters.

- **`202`:** `{"received": true, "message": "Thanks. Someone will review
  this story."}`. One flag per visitor per story counts: flagging again
  is accepted and ignored.
- **`404`:** no story with that id is being served (including withdrawn
  stories).
- **`422`:** an unknown category, a comment that is too long, or extra
  fields.
- **`503`:** stories are off.

Flags put the story in the human review queue (see
[Human Review Workflow](../architecture/Review_Workflow.md)). Visitors are
identified only by the salted hash used for rate limits.

## Evidence expansion

By default each evidence item is a summary: `id`, `kind`, `statement` and
`confidence`. With `expand=evidence`, `detail` holds the whole item from the
[Evidence Data Model](../architecture/Evidence_Data_Model.md): its metrics
(value, unit, expected value), its window, its source (rollup, statistic,
anomaly or observations), and `observations`, the exact filter over raw
observations behind it. Those can be fetched from the
[observations API](./API_Examples.md) while raw data is retained
(`observations.retained`). For an anomaly, `/anomalies/{id}/observations`
([Anomaly API](./Anomaly_API.md)) gives them directly.

## Regeneration

`"regenerate": true` asks for a new story even if one is stored. The new
story is served to everyone from then on. Regenerations are limited per
event (default 3 a day, `RADIO_ATLAS_AI_REGENERATIONS_PER_DAY`); past the
limit the existing story is served with `status: previous` and
`reason: rate_limited`.

## Visitors and limits

Each visitor may cause a limited number of model calls (default 10 an hour,
`RADIO_ATLAS_AI_VISITOR_CALLS_PER_HOUR`). Serving a stored story doesn't
count. A visitor is a salted SHA-256 (HMAC) of their IP address, truncated
to 32 hex characters, used only in memory for rate limits. Raw addresses
are never stored or logged.

The address is the `X-Forwarded-For` entry
`RADIO_ATLAS_TRUSTED_PROXY_HOPS` from the right (Render runs one proxy,
which appends the address it saw). Entries a client adds itself come first
and are ignored, so a client can't change its identity by sending the
header.

The daily budget ($2, `RADIO_ATLAS_AI_DAILY_BUDGET_USD`) is the hard cap
across all visitors.

## Configuration

| Setting | Default | Meaning |
| --- | --- | --- |
| `RADIO_ATLAS_QSO_STORIES_ENABLED` | `false` | Both endpoints return `503` until this is `true` |
| `RADIO_ATLAS_VISITOR_HASH_SALT` | unset | Secret, at least 16 characters. Without it, `POST` returns `503`: an unsalted hash of an IPv4 address could be reversed |
| `RADIO_ATLAS_TRUSTED_PROXY_HOPS` | `1` | `0` uses the connection's address and ignores `X-Forwarded-For` |
| `RADIO_ATLAS_AI_PROVIDER` | `mock` | `anthropic` for real stories (needs `ANTHROPIC_API_KEY`); see [AI Provider Contract](../architecture/AI_Provider_Contract.md) |

To switch stories on in production: set the salt as a secret environment
variable in the Render dashboard, set `RADIO_ATLAS_AI_PROVIDER=anthropic` and
`ANTHROPIC_API_KEY`, then `RADIO_ATLAS_QSO_STORIES_ENABLED=true`. With the
`mock` provider, requests return `unavailable` (its answers aren't stories),
after running the evidence queries, so leave stories off until then.

## Errors

| Status | `code` | When |
| --- | --- | --- |
| 404 | `anomaly_not_found` | `anomaly_id` doesn't exist |
| 404 | `qso_story_not_found` | No story with that id |
| 422 | `validation_error` | Both or neither of `anomaly_id` and `subject`; a time without a timezone; a window that is empty, longer than 7 days or not yet ended; unknown fields |
| 503 | `qso_stories_unavailable` | Stories are switched off, or no visitor salt is set |

## Tests

`tests/unit/api/test_qso_stories.py` runs both endpoints with a scripted
model and in-memory storage: generation, cached serving, evidence
expansion, reading by id, regeneration and its limit with `Retry-After`,
evidence-only for an event with no evidence, anomaly subjects, unknown
anomalies, invalid requests, switched off, no salt, and the OpenAPI schema.
`test_visitors.py` covers the forwarded address, the salted hash and the
salt rules.
