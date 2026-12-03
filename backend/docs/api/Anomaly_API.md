# Anomaly API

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

## Events

The list returns an array of events; `GET /api/v1/anomalies/{anomaly_id}`
returns one. Both use the same shape. These examples were captured from the
API running against synthetic data: a surge on 20m FT8 to about 25 times its
usual hourly count, and a Kp 7 reading.

A propagation event. Its evidence had 4 signals (observation count,
unique senders, unique receivers and average SNR); only the first is
shown here:

```json
{
  "id": "eaa31f92-c1cd-566e-8b3d-d887afcbc9bb",
  "anomaly_type": "propagation",
  "subtype": null,
  "severity": "minor",
  "score": 0.596255,
  "resolution": "hour",
  "bucket_start": "2026-11-28T14:00:00Z",
  "bucket_end": "2026-11-28T15:00:00Z",
  "dimension_type": "band",
  "dimension_key": "band=20m|mode=FT8",
  "primary_metric": "observation_count",
  "direction": "high",
  "robust_z": 4.311071,
  "detector_version": "composite-v1.3d37e08d18",
  "baseline_version": "seasonal-mad-v1.f5af9cb2e6",
  "evidence": {
    "solar": null,
    "signals": [
      {
        "scale": 0.5,
        "center": 3.7376696182833684,
        "metric": "observation_count",
        "weight": 1.0,
        "robust_z": 4.3111,
        "direction": "high",
        "magnitude": 0.7185,
        "actual_value": 1025.0,
        "sample_count": 27,
        "expected_value": 41.0,
        "baseline_method": "seasonal_median_mad",
        "baseline_quality": "sufficient"
      }
    ],
    "excluded": [],
    "explanation": "observation_count was 1025, above the expected 41 (robust z +4.3); 3 metrics moved the same way.",
    "baseline_as_of": "2026-11-28T00:00:00+00:00",
    "ingestion_ratio": 15.0571,
    "agreeing_signals": 3
  },
  "source_observations": {
    "kind": "spots",
    "href": "/api/v1/anomalies/eaa31f92-c1cd-566e-8b3d-d887afcbc9bb/observations",
    "start_time": "2026-11-28T14:00:00Z",
    "end_time": "2026-11-28T15:00:00Z",
    "filters": {
      "band": "20m",
      "mode": "FT8"
    },
    "retained": false
  }
}
```

A solar event, which comes from NOAA storm thresholds rather than a baseline:

```json
{
  "id": "e3123dea-acfe-5f41-a56f-aa73f5852459",
  "anomaly_type": "solar",
  "subtype": null,
  "severity": "major",
  "score": 0.777778,
  "resolution": "hour",
  "bucket_start": "2026-11-28T03:00:00Z",
  "bucket_end": "2026-11-28T04:00:00Z",
  "dimension_type": "solar",
  "dimension_key": "observation_type=kp_index",
  "primary_metric": "kp_index",
  "direction": "high",
  "robust_z": null,
  "detector_version": "composite-v1.3d37e08d18",
  "baseline_version": "seasonal-mad-v1.f5af9cb2e6",
  "evidence": {
    "solar": {
      "kp_max": 7.0,
      "storm_level": "G3"
    },
    "signals": [],
    "excluded": [],
    "explanation": "Geomagnetic storm level G3 (Kp 7).",
    "threshold_name": "noaa_g3"
  },
  "source_observations": {
    "kind": "solar_conditions",
    "href": "/api/v1/anomalies/e3123dea-acfe-5f41-a56f-aa73f5852459/observations",
    "start_time": "2026-11-28T03:00:00Z",
    "end_time": "2026-11-28T04:00:00Z",
    "filters": {
      "observation_type": "kp_index"
    },
    "retained": true
  }
}
```

| Field | Meaning |
| --- | --- |
| `id` | Stable UUID derived from detector version, resolution, bucket and dimension, so rescoring updates an event in place |
| `anomaly_type` | `propagation` (band activity), `station` (one station's activity) or `solar` (geomagnetic storm) |
| `severity`, `score` | `info` < `minor` < `major` < `critical`, from a score of 0–1. Band events are stored from `info`; station and solar events from `minor`. |
| `bucket_start`, `bucket_end`, `resolution` | The hour or day the event covers, half-open |
| `dimension_type`, `dimension_key` | What moved: `band=20m\|mode=FT8`, `callsign=K1ABC\|direction=receiver` or `observation_type=kp_index` |
| `primary_metric`, `direction`, `robust_z` | The metric that scored highest, whether it rose or fell, and how many robust standard deviations from its baseline (null for solar events) |
| `detector_version`, `baseline_version` | The scoring and baseline configurations that produced the event |
| `evidence.explanation` | One-sentence summary for display |
| `evidence.signals` | Per metric: actual and expected value, robust z, weight and baseline quality. `center` and `scale` are in `log1p` space. |
| `evidence.ingestion_ratio`, `agreeing_signals` | Reports across all bands in the bucket divided by their combined baseline (below 0.25 the bucket is treated as an ingestion problem and not scored), and how many metrics moved the same way |
| `evidence.solar` | For solar events: the highest Kp and its NOAA storm level |

The scoring method is in [`Anomaly_Scoring.md`](../architecture/Anomaly_Scoring.md).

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

For the solar event above, `GET /api/v1/anomalies/e3123dea-acfe-5f41-a56f-aa73f5852459/observations?limit=2` returns:

```json
{
  "anomaly_id": "e3123dea-acfe-5f41-a56f-aa73f5852459",
  "kind": "solar_conditions",
  "start_time": "2026-11-28T03:00:00Z",
  "end_time": "2026-11-28T04:00:00Z",
  "filters": {
    "observation_type": "kp_index"
  },
  "retained": true,
  "spots": [],
  "solar_conditions": [
    {
      "id": 6,
      "provider_id": 5,
      "observation_type": "kp_index",
      "observed_at": "2026-11-28T03:10:00Z",
      "value": 4.0,
      "unit": null,
      "data": {}
    },
    {
      "id": 7,
      "provider_id": 5,
      "observation_type": "kp_index",
      "observed_at": "2026-11-28T03:40:00Z",
      "value": 7.0,
      "unit": null,
      "data": {}
    }
  ]
}
```

The propagation event above has `retained: false` (its spots have aged out),
so its observation list is empty.

## Errors

Errors use the standard envelope, `{"error": {"code": "...", "message": "..."}}`.

| Status | Code | When |
| --- | --- | --- |
| 400 | `invalid_time_range` | `start_time` after `end_time` |
| 404 | `anomaly_not_found` | Unknown `anomaly_id` |
| 422 | `validation_error` | Unknown `anomaly_type`, `severity`, `min_severity` or `resolution`; `limit` outside 1–500; an id that isn't a UUID. `details` lists each problem. |
