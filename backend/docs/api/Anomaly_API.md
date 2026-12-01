# Anomaly API (Phase 3 Story 5.4)

Read-only access to the anomaly events stored by Story 5.3
(`backend/docs/architecture/Anomaly_Scoring.md`). The endpoints return events only
while the worker runs with `RADIO_ATLAS_ANOMALIES_ENABLED=true`, or after a backfill
with `anomalies_cli --write`.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/v1/anomalies` | List events, newest first |
| `GET /api/v1/anomalies/{anomaly_id}` | One event with its evidence |
| `GET /api/v1/anomalies/{anomaly_id}/observations` | The raw observations the event was scored from |

## List filters

| Parameter | Meaning |
| --- | --- |
| `anomaly_type` | `propagation`, `station` or `solar`. Repeat to match several. |
| `severity` | Exact severity: `info`, `minor`, `major` or `critical`. Repeat to match several. |
| `min_severity` | This severity or higher (info < minor < major < critical). |
| `start_time`, `end_time` | UTC date range. An event matches when its bucket overlaps the range: `bucket_end > start_time` and `bucket_start <= end_time`. |
| `resolution` | `hour` or `day`. |
| `detector_version` | Defaults to the current detector version, so events stored under earlier thresholds are not mixed in. |
| `limit`, `offset` | Pagination. `limit` is 1–500 (default 100). |

Ordering is bucket start (newest first), then severity (highest first), then
score. Unknown filter values return `422 validation_error`. An inverted range
returns `400 invalid_time_range`.

```sh
curl "http://localhost:8000/api/v1/anomalies?anomaly_type=propagation&min_severity=minor&start_time=2026-11-20T00:00:00Z&end_time=2026-11-21T00:00:00Z"
```

## Links to source observations

Every event has a `source_observations` link with the exact filter its rollup
was built from, over the half-open bucket `[start_time, end_time)`:

| Event dimension | Source | Filter |
| --- | --- | --- |
| Band (`band=10m\|mode=FT8`) | PSK Reporter spots | same band and mode |
| Station (`callsign=K1ABC\|direction=receiver`) | PSK Reporter spots | callsign as receiver (or as sender) |
| Solar (`observation_type=kp_index`) | NOAA solar conditions | same observation type |

```json
"source_observations": {
  "kind": "spots",
  "href": "/api/v1/anomalies/6f1c0a52-8d3e-5b7a-9c41-2e8f0d6b3a17/observations",
  "start_time": "2026-11-20T14:00:00Z",
  "end_time": "2026-11-20T15:00:00Z",
  "filters": {"band": "10m", "mode": "FT8"},
  "retained": true
}
```

`href` returns the observations oldest first, with `limit`/`offset` pagination.
Spots come back in `spots` and solar readings in `solar_conditions`, with the same
item shapes as `/api/v1/observations` and `/api/v1/solar-conditions`.

**Retention.** Raw spots are kept only for the spot retention window
(`RADIO_ATLAS_SPOT_RETENTION_DAYS`), while events are kept indefinitely.
`retained` is true when the event's bucket falls on or after the oldest UTC day that
still has raw rows. When it is false, the observation list is empty or partial, and
the event's stored `evidence` is the record. No spot copies are stored per event, so
linking adds no storage.

Unknown IDs return `404 anomaly_not_found`.
