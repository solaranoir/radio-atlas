# Timeline API

Phase 3 Story 4.2 implements `GET /api/v1/timeline`. The generated OpenAPI
document at `/openapi.json` includes query constraints and response models.
See the [design contract](../architecture/Timeline_Data_Model.md) for temporal,
coverage, and scrubbing semantics.

## Requests

```sh
curl 'http://localhost:8000/api/v1/timeline'
curl 'http://localhost:8000/api/v1/timeline?start_time=2026-09-01T00:00:00Z&end_time=2026-09-03T00:00:00Z&resolution=hour&max_buckets=48&event_limit=10'
```

Omit both timestamps to select full raw-observation history; otherwise provide
both with a timezone and a strictly increasing range. Offset timestamps are
converted to UTC. Ranges are inclusive at start and exclusive at end.

| Query | Default | Constraint |
| --- | --- | --- |
| `start_time`, `end_time` | null | Both or neither; aware RFC 3339 timestamps |
| `resolution` | auto | auto, minute, hour, day |
| `max_buckets` | 512 | 1–2048 |
| `include_events` | true | Boolean |
| `event_limit` | 100 | 1–500 |
| `event_cursor` | null | Opaque continuation, at most 1024 characters |

An explicit resolution is the minimum display width; long ranges still group
source units to meet the bucket cap. `bucket_seconds` reports the actual width.
The final bucket can be shorter. Every display interval is returned, including
zero counts. Normalization uses the largest visible count.

Minute data counts all raw spots, so buckets older than the raw retention window (see `docs/deployment/Render.md`) return zero even if there was activity. Hour/day data counts band-resolved spots from
rollups, with raw counts restricted to partial source boundaries. No per-bucket
queries are issued. Missing rollups cannot establish completeness, so their
`aggregation_status` remains `unknown`. Raw-only output uses `not_applicable`.
No new database migration, dependency, or configuration is required.

## Response

Captured from the API running against synthetic data: three hours at hour
resolution, with the busiest hour marked as an activity peak.

```sh
curl 'http://localhost:8000/api/v1/timeline?start_time=2026-11-29T00:00:00Z&end_time=2026-11-29T03:00:00Z&resolution=hour&max_buckets=3&event_limit=2'
```

```json
{
  "schema_version": 1,
  "generated_at": "2026-12-03T20:42:13.327039Z",
  "history": {
    "start_time": "2026-10-31T15:00:00Z",
    "end_time": "2026-11-29T02:58:00.000001Z"
  },
  "start_time": "2026-11-29T00:00:00Z",
  "end_time": "2026-11-29T03:00:00Z",
  "source_resolution": "hour",
  "bucket_seconds": 3600,
  "density_coverage": "band_resolved_observations",
  "aggregation_status": "unknown",
  "buckets": [
    {
      "start_time": "2026-11-29T00:00:00Z",
      "end_time": "2026-11-29T01:00:00Z",
      "observation_count": 24,
      "normalized_density": 0.4
    },
    {
      "start_time": "2026-11-29T01:00:00Z",
      "end_time": "2026-11-29T02:00:00Z",
      "observation_count": 60,
      "normalized_density": 1.0
    },
    {
      "start_time": "2026-11-29T02:00:00Z",
      "end_time": "2026-11-29T03:00:00Z",
      "observation_count": 30,
      "normalized_density": 0.5
    }
  ],
  "events": [
    {
      "id": "activity:band_resolved_observations:3600:2026-11-29T01:00:00+00:00:2026-11-29T02:00:00+00:00",
      "event_type": "activity_peak",
      "source": "timeline_activity",
      "start_time": "2026-11-29T01:00:00Z",
      "end_time": "2026-11-29T02:00:00Z",
      "severity": "info",
      "label": "Elevated radio activity",
      "observation_count": 60,
      "metadata": {}
    }
  ],
  "next_event_cursor": null
}
```

| Field | Meaning |
| --- | --- |
| `schema_version` | Always 1 |
| `history` | Range of all stored data: from the oldest raw spot or rollup bucket to just after the newest one. `end_time` is exclusive, hence the extra microsecond. Rollups outlive raw spots, so history reaches back further than the retention window. |
| `start_time`, `end_time` | The range returned: the request's bounds, or `history` when they were omitted |
| `source_resolution` | Data the counts came from: `minute` (raw spots), `hour` or `day` (rollups) |
| `bucket_seconds` | Actual bucket width; the last bucket can be shorter |
| `density_coverage` | `all_observations` (raw spots, including spots without a band) or `band_resolved_observations` (rollups, which skip spots without a band) |
| `aggregation_status` | `unknown` for rollup data, since missing rollups can't be told from quiet hours; `not_applicable` for raw data |
| `buckets[].normalized_density` | `observation_count` divided by the largest count in the response, 0–1 |
| `events` | Activity peaks, oldest first, at most `event_limit` per page |
| `next_event_cursor` | Pass back as `event_cursor` for the next page of events; null on the last page |

Timeline events are activity peaks computed from the counts. Anomaly events
are separate: fetch them from `GET /api/v1/anomalies` with the same range
([Anomaly API](./Anomaly_API.md)), as the frontend does for the timeline's
anomaly lane.

## Events and continuation

Activity peaks are informative interval markers, not anomaly classifications.
Strict neighbor maxima qualify if at least twice the visible median and at
least two observations. IDs include coverage, width, and interval boundaries.
Equal-count plateaus are excluded.

To continue, repeat the same bounds and all options with the returned
`next_event_cursor`. Continuations are bound to history metadata and density
counts. A changed range, options, or density snapshot yields HTTP 409; refresh
without a cursor. Cursors are positional read continuations, not authentication
credentials or authorization tokens.

Empty history with omitted bounds returns null range/width/source metadata,
empty arrays, and no cursor. Explicit ranges on empty history return zero
buckets.

| HTTP status | Meaning |
| --- | --- |
| 200 | Timeline returned |
| 400 | Invalid range, naive timestamp, or incompatible options |
| 409 | Invalid, incompatible, or stale marker cursor |
| 422 | Malformed query value or parameter outside declared limits |
| 500 | Source counts exceed the safe JSON integer range or response validation fails |

Errors follow `{"error":{"code":"...","message":"..."}}`; query validation
also provides details. The endpoint only reads history; to play it back, create
a replay session ([Replay API](./Replay_API.md)).
