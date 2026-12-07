# Forecast API

Phase 4 Epic 6. Hour-by-hour forecasts of when bands open and when stations
are active, from the [forecast engine](../architecture/Forecast_Engine.md).
Forecasts are statistical: they make no AI calls and cost nothing to serve.

## Band forecasts

```http
GET /api/v1/forecasts/bands
```

| Parameter | Default | Notes |
| --- | --- | --- |
| `band` | every band with reports in the last 2 days | Repeatable: `?band=10m&band=15m`. An amateur band name (`2200m` to `23cm`), case-insensitive; at most 20 |
| `mode` | every mode | Repeatable, case-insensitive. 1 to 16 letters, digits or hyphens; at most 20 |
| `horizon_hours` | `24` | 1 to 48, counted from the next whole UTC hour |
| `model` | the configured default (`seasonal_baseline`) | `seasonal_baseline` or `persistence` |

With no `band` or `mode`, every band and mode heard in the last 2 days is
forecast. A band you name that hasn't been heard isn't dropped: it is
listed under `unavailable` with its reason, so a request for 160m says why
there is no forecast.

## Station forecasts

```http
GET /api/v1/forecasts/stations?callsign=K1ABC
```

| Parameter | Default | Notes |
| --- | --- | --- |
| `callsign` | required | Up to 32 letters, digits, `/` or `-`, case-insensitive (`K1ABC/P`) |
| `direction` | `sender` | `sender`: when it will be heard. `receiver`: when it will hear others |
| `horizon_hours`, `model` | as above | |

## Response

Both endpoints return the same shape:

```json
{
  "forecasts": [
    {
      "target": {"kind": "band", "label": "10m FT8", "band": "10m", "mode": "FT8",
                 "callsign": null, "direction": null},
      "issued_at": "2026-12-06T10:20:00Z",
      "data_through": "2026-12-06T10:00:00Z",
      "expires_at": "2026-12-06T12:00:00Z",
      "model": {"name": "seasonal_baseline", "version": "seasonal-baseline-v3.98e2ae6d25"},
      "opening_definition": "opening-v2",
      "opening_threshold": 30560.0,
      "opening_description": "10m FT8 is open in an hour with at least 30,560 reports (25% of its typical daily peak)",
      "method_notes": ["Based on the same hour on each of the last 28 days, recent days counting more."],
      "hours": [
        {
          "start": "2026-12-06T11:00:00Z",
          "opening_probability": 0.82,
          "activity": {"expected": 41230.0, "lower": 18000.0, "upper": 66000.0, "coverage": 0.84},
          "confidence": {"level": "high", "score": 0.71, "history_hours": 28, "coverage": 1.0,
                         "reasons": ["Based on all 28 recent days of this hour."],
                         "drivers": [{"name": "history", "factor": 0.71, "detail": "..."}]}
        }
      ]
    }
  ],
  "unavailable": [
    {"target": {"kind": "band", "label": "160m CW", "...": "..."},
     "reason": "no_history",
     "message": "No reports for 160m CW in the 30 days before the forecast"}
  ]
}
```

- **`hours`**: one entry per UTC hour, in order. `opening_probability` is
  the chance the target is open in that hour, by `opening_description`.
- **`activity`**: the expected reports in the hour and a range that should
  contain the outcome `coverage` of the time. It is `null` when there is
  too little history to state one, and always `null` for `persistence`.
- **`confidence`**: `high`, `medium` or `low`, with a score and the reasons
  it was lowered. See
  [Confidence scoring](../architecture/Forecast_Engine.md#confidence-scoring).
- **`opening_threshold`**: for bands, the reports in an hour that count as
  open. `null` for stations, which are active when heard at all.
- **`unavailable`**: targets asked for that couldn't be forecast. `reason`
  is `no_history` (nothing heard, or not enough complete days to know the
  band's usual peak), `too_little_history` (not enough for the model) or
  `forecast_failed` (the forecast failed the engine's consistency checks;
  it is logged and not shown). `message` is written for people.

A request where nothing can be forecast still returns `200`, with an empty
`forecasts` list.

`issued_at` is when it was computed, `data_through` the last complete
hour it used, and `expires_at` the end of its first hour.

## Caching

A forecast can't change until the next hourly rollup, about :15 past each
hour. The API computes each forecast once per rollup and serves it from
memory until then. It sets `Cache-Control: public, max-age=…` to the
seconds until that rollup, so browsers and proxies can cache it too.

## Errors

Errors use the API's standard envelope:

| Status | `error.code` | When |
| --- | --- | --- |
| `422` | `unsupported_horizon` | `horizon_hours` outside 1–48, or beyond what the chosen model forecasts |
| `422` | `validation_error` | A malformed parameter: `horizon_hours` not a number, an unknown `model`, a name that isn't an amateur band, a malformed mode or callsign, more than 20 bands or modes, or no `callsign`. `error.details` names the parameter |
| `500` | `response_validation_error` | The response failed its own schema (a bug; nothing partial is sent) |

```json
{"error": {"code": "unsupported_horizon",
           "message": "horizon_hours must be between 1 and 48; got 72"}}
```

A band that is a real amateur band but isn't ingested, or a station never
heard, is not an error: it is listed under `unavailable`.

## Tests

- `tests/unit/api/test_forecasts.py`: the endpoint handlers on the real
  forecast service with an in-memory history. It covers scoping,
  unavailable targets, horizon and model choice, caching, every
  validation error, broken forecasts, and the cache on its own.
- `tests/integration/forecast/test_forecast_api.py`: the API against
  Postgres and the real engine. Bands and stations are forecast from
  seeded rollups, incomplete hours aren't read, and invalid requests are
  rejected before any query. Every response is checked against the
  published OpenAPI schema: types, required fields and no extra fields.
