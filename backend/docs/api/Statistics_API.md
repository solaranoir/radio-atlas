# Statistics API

Read-only access to the computed statistics described in
`backend/docs/architecture/Statistics_Metrics.md`, read from the hourly and
daily rollups (`Analytics_Aggregation_Schema.md`). The statistics dashboard
(Phase 3 Story 6.3) is built on these three endpoints.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/v1/statistics/bands` | Band activity and signal quality per bucket |
| `GET /api/v1/statistics/stations` | Station activity totals over the range |
| `GET /api/v1/statistics/solar-correlation` | Correlation of a solar measure with radio activity |

All three take `start_time` (inclusive) and `end_time` (exclusive) in UTC and
`resolution` (`hour`, the default, or `day`). A bucket is in range when its
start is. An inverted range returns `400 invalid_time_range`.

## Band statistics

Filters: `band`, `mode`. One row per band, mode and bucket, ordered by bucket,
band and mode. Each row carries the observation count, active stations, the
baseline (mean of the preceding 24 hours, or 7 days for daily buckets, with
missing buckets counted as zero), opening strength, and SNR quality.

The endpoint reads the range and its baseline window in two queries and
computes every bucket from them. It no longer reads or writes the per-bucket
Redis entries that `StatisticsService.get_band_statistics` still uses for
single-bucket lookups.

## Station statistics

Filters: `callsign`, `limit`. Each row totals one callsign over the whole range:
observations sent and received, and combined SNR quality. Station rollups are
not split by band or mode, so there are no band or mode filters.

| Parameter | Meaning |
| --- | --- |
| `callsign` | One station. `limit` is ignored when it is set. |
| `limit` | 1–500. Return only the busiest stations, ranked by observations sent plus received (ties by callsign), busiest first. |

Without either parameter the endpoint returns every callsign in the range. That
can be tens of thousands of rows for a day of production data, so clients
should pass `limit`.

```sh
curl "$API/api/v1/statistics/stations?start_time=2026-12-01T00:00:00Z&end_time=2026-12-02T00:00:00Z&limit=15"
```

## Solar correlation

Required: `observation_type` (for example `kp_index`, `solar_flux`,
`sunspot_number`). Filters: `band`, `mode`.

Solar readings are averaged per bucket and paired with that bucket's radio
activity, summed across the selected bands and modes. The response gives
Pearson r and the sample count for activity and for signal quality (SNR).
`points` lists the paired buckets oldest first, so clients can plot the data
behind r:

```json
{
  "observation_type": "kp_index",
  "activity": { "correlation": -0.42, "sample_count": 23 },
  "signal_quality": { "correlation": 0.08, "sample_count": 21 },
  "points": [
    {
      "bucket_start": "2026-12-01T03:00:00Z",
      "solar_value": 4.33,
      "observation_count": 182,
      "average_snr_db": -11.4
    }
  ]
}
```

`average_snr_db` is null for a bucket with no SNR samples. Such buckets count
toward the activity correlation but not the signal-quality one. Buckets with a
solar reading but no radio activity, or the reverse, are not paired.
