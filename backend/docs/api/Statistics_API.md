# Statistics API

Read-only access to the computed statistics described in
[`Statistics_Metrics.md`](../architecture/Statistics_Metrics.md), read from the
hourly and daily rollups ([`Analytics_Aggregation_Schema.md`](../architecture/Analytics_Aggregation_Schema.md)).
The statistics dashboard (Phase 3 Story 6.3) is built on these three endpoints.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/v1/statistics/bands` | Band activity and signal quality per bucket |
| `GET /api/v1/statistics/stations` | Station activity totals over the range |
| `GET /api/v1/statistics/solar-correlation` | Correlation of a solar measure with radio activity |

The examples on this page were captured from the API running against
synthetic data.

## Common parameters

| Parameter | Default | Meaning |
| --- | --- | --- |
| `start_time` | required | Start of the range, inclusive. ISO 8601 with a timezone. |
| `end_time` | required | End of the range, exclusive. |
| `resolution` | `hour` | `hour` or `day`: which rollups to read. |

A bucket is in range when its start is. Rollups are written by the worker
once an hour (or day) has finished, so the current hour appears about an
hour later. Ranges older than the raw retention window still work, because
rollups are kept after raw spots are deleted.

## Band statistics

`GET /api/v1/statistics/bands`. Optional filters: `band` (for example `20m`)
and `mode` (for example `FT8`). Returns one row per band, mode and bucket,
ordered by bucket, band and mode; buckets with no activity are omitted.

```sh
curl "$API/api/v1/statistics/bands?start_time=2026-11-29T00:00:00Z&end_time=2026-11-29T03:00:00Z&band=20m"
```

```json
[
  {
    "bucket_start": "2026-11-29T01:00:00Z",
    "bucket_end": "2026-11-29T02:00:00Z",
    "resolution": "hour",
    "band": "20m",
    "mode": "FT8",
    "activity": {
      "observation_count": 40,
      "active_station_count": 6,
      "baseline_observation_count": 70.95833333333333,
      "opening_strength": 0.5637110980622432
    },
    "signal_quality": {
      "snr_sample_count": 40,
      "snr_coverage": 1.0,
      "average_snr_db": -8.125,
      "minimum_snr_db": -20,
      "maximum_snr_db": 4
    }
  }
]
```

The example shows one of the three rows returned.

| Field | Meaning |
| --- | --- |
| `observation_count` | Reports in the bucket |
| `active_station_count` | Distinct senders plus distinct receivers |
| `baseline_observation_count` | Mean reports per bucket over the preceding 24 hours (7 days for `day`), counting missing buckets as zero. Null without history. |
| `opening_strength` | `observation_count / baseline_observation_count`. Above 1 is busier than usual. Null when the baseline is null or 0. |
| `snr_sample_count`, `snr_coverage` | Reports with an SNR, and that count as a fraction of all reports |
| `average_snr_db`, `minimum_snr_db`, `maximum_snr_db` | SNR over the reports that have one. Null when there are none. |

The endpoint reads the range and its baseline window in two queries and
computes every bucket from them. It doesn't use the Redis cache (see #116).

## Station statistics

`GET /api/v1/statistics/stations`. Each row totals one callsign over the
whole range: reports it sent, reports it received, and combined SNR quality.
Station rollups are not split by band or mode, so there are no band or mode
filters.

| Parameter | Meaning |
| --- | --- |
| `callsign` | One station. `limit` is ignored when it is set. |
| `limit` | 1–500. Return only the busiest stations, ranked by reports sent plus received (ties by callsign), busiest first. |

**How `limit` ranks.** The aggregation jobs store each hour's and each day's 500
busiest callsigns, and the ranking sums those lists over the range. It is exact
for a single bucket. Over several buckets, a station that falls just outside
the top 500 in some of them is counted only where it made the list, so it could
rank slightly low; the leaders are unaffected in practice. After an upgrade, the
worker builds the lists for existing rollups newest first (48 hours and 7 days
per hourly run), so older ranges rank only once their buckets are done.

Without either parameter the endpoint returns every callsign in the range. That
can be tens of thousands of rows for a day of production data, so clients
should pass `limit`.

```sh
curl "$API/api/v1/statistics/stations?start_time=2026-11-29T00:00:00Z&end_time=2026-11-29T03:00:00Z&limit=2"
```

```json
[
  {
    "start_time": "2026-11-29T00:00:00Z",
    "end_time": "2026-11-29T03:00:00Z",
    "resolution": "hour",
    "callsign": "G4JKL",
    "activity": {
      "sender_activity": 0,
      "receiver_activity": 38,
      "total_station_activity": 38
    },
    "signal_quality": {
      "snr_sample_count": 38,
      "snr_coverage": 1.0,
      "average_snr_db": -8.447368421052632,
      "minimum_snr_db": -20,
      "maximum_snr_db": 4
    }
  }
]
```

The example shows the first of the two rows returned.

## Solar correlation

`GET /api/v1/statistics/solar-correlation`. Required: `observation_type`
(for example `kp_index`, `solar_flux`, `sunspot_number`). Optional filters:
`band`, `mode`.

Solar readings are averaged per bucket and paired with that bucket's radio
activity, summed across the selected bands and modes. The response gives
Pearson r and the sample count for activity and for signal quality (SNR).
`points` lists the paired buckets oldest first, so clients can plot the data
behind r:

```sh
curl "$API/api/v1/statistics/solar-correlation?start_time=2026-11-29T00:00:00Z&end_time=2026-11-29T03:00:00Z&observation_type=kp_index"
```

```json
{
  "start_time": "2026-11-29T00:00:00Z",
  "end_time": "2026-11-29T03:00:00Z",
  "resolution": "hour",
  "observation_type": "kp_index",
  "band": null,
  "mode": null,
  "activity": { "correlation": 0.3429084651407011, "sample_count": 3 },
  "signal_quality": { "correlation": -0.4302098460667032, "sample_count": 3 },
  "points": [
    {
      "bucket_start": "2026-11-29T00:00:00Z",
      "solar_value": 2.33,
      "observation_count": 24,
      "average_snr_db": -8.25
    },
    {
      "bucket_start": "2026-11-29T01:00:00Z",
      "solar_value": 3.67,
      "observation_count": 60,
      "average_snr_db": -8.083333333333334
    }
  ]
}
```

The example shows two of the three points returned.

`correlation` is null with fewer than two pairs or when either side doesn't
vary. `average_snr_db` is null for a bucket with no SNR samples. Such buckets
count toward the activity correlation but not the signal-quality one. Buckets
with a solar reading but no radio activity, or the reverse, are not paired.
Three points, as here, are far too few for r to mean anything.

## Errors

Errors use the standard envelope, `{"error": {"code": "...", "message": "..."}}`.

| Status | Code | When |
| --- | --- | --- |
| 400 | `invalid_time_range` | `start_time` after `end_time` |
| 422 | `validation_error` | Missing `start_time`, `end_time` or `observation_type`; unknown `resolution`; `limit` outside 1–500; a timestamp that doesn't parse. `details` lists each problem. |
| 503 | `query_timeout` | A database query ran past the API's statement timeout (30 s on Render). Try a shorter range. |

```json
{
  "error": {
    "code": "invalid_time_range",
    "message": "start_time must be before or equal to end_time"
  }
}
```

An empty range, or filters that match nothing, return `200` with an empty
list (or, for solar correlation, null correlations and no points).
