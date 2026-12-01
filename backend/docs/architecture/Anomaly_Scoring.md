# Anomaly Scoring (Phase 3 Story 5.3)

Story 5.3 turns Story 5.2's baselines into stored, explainable anomaly events.
`Anomaly_Detection.md` sections 6.4–7 and 9–11 hold the design. `Anomaly_Baselines.md`
covers the inputs.

> **All thresholds are provisional.** They will be calibrated with
> `anomalies_cli` once about four weeks of continuous rollups exist (see
> `Anomaly_Detection.md` section 8.4). Each threshold is part of the detector
> version, so changing one never reinterprets stored events.

## Pipeline

```
rollups (bucket) ─┐
baselines (slot) ─┼─► SignalEvidence per metric ─► composite score ─► severity ─► class
Kp (bucket)  ─────┘                                                              │
                                                                     gates ◄─────┘
                                                                       │
                                                           anomalies table (JSONB evidence)
```

## Scoring

For each band/mode and stored station, in each bucket where ingestion was running:

1. **Evidence.** Each weighted metric with a usable baseline (`sufficient` or
   `degenerate`) gets `robust_z = 0.6745 × (actual − center) / scale`, computed in
   model space. Metrics with a sparse or insufficient baseline, or a missing value,
   go in `evidence.excluded` with a reason. They never count as "normal".
2. **Component and composite.** Each metric's component is `min(|z|, 6) / 6`. The
   composite score is the weighted mean of the components for the scored metrics.

   | Dimension | Weights |
   | --- | --- |
   | Band | observation_count 1.0, unique_sender_count 0.75, unique_receiver_count 0.75, snr_avg_db 0.5 |
   | Station | observation_count 1.0, unique_counterparty_count 0.75, snr_avg_db 0.5 |

3. **Signal requirement.** An event needs at least one signal, meaning a metric with
   `|z| ≥ 3`. The primary metric is the signal with the largest weighted component.
   Agreeing signals are the signals that move in the same direction as the primary.
4. **Severity.** The highest band whose score and agreement are both met wins:

   | Severity | Min score | Min agreeing signals |
   | --- | ---: | ---: |
   | info | 0.35 | 1 |
   | minor | 0.50 | 1 |
   | major | 0.65 | 2 |
   | critical | 0.85 | 3 |

   One metric spiking alone tops out at minor. Major and critical events need several
   metrics to agree.
5. **Class.** Band events are `propagation` and station events are `station`. When a
   radio event coincides with a geomagnetic storm (Kp ≥ 5), it gets
   `subtype = "mixed"`. The evidence and explanation call this correlation, not cause.

## Solar events

Solar events use NOAA G-scale thresholds on the highest Kp reading within the bucket.
They are not compared against a learned baseline.

| Kp | Level | Severity |
| --- | --- | --- |
| ≥ 5, ≥ 6 | G1, G2 | minor |
| ≥ 7 | G3 | major |
| ≥ 8, ≥ 9 | G4, G5 | critical |

Solar events are scored for every bucket, including PSK ingestion outages, because
they don't depend on spot data.

## Gates (Anomaly_Detection.md section 11)

| Case | Behavior |
| --- | --- |
| No data from any band in the bucket (outage) | The bucket is not scored for radio events, so an outage never looks like a quiet band. |
| Partial outage | `ingestion_ratio` = total band observations ÷ the baselines' expected total. Below 0.25, `low`-direction radio events are suppressed. Surges are never suppressed. |
| Sparse or insufficient baseline | The metric is excluded. If no signals remain, there is no event. |
| No stored baselines for a bucket | The bucket is skipped, and stored events for that bucket are left untouched. |
| Storage threshold | Stored only at band info+, station minor+, solar minor+. `score_window` still returns everything for calibration. |

## Storage

`anomalies` table:

- **ID:** a deterministic UUIDv5 of (detector version, dimension, resolution, bucket).
- **Columns:** the relational columns used for filtering (bucket, type, severity,
  score, dimension, primary metric, direction, robust z, versions).
- **`evidence` (JSONB):**
  - every signal, with its actual and expected values, z, weight, baseline quality and
    method, center, scale and sample count
  - the excluded metrics and why
  - the agreeing count, solar context, ingestion ratio and baseline `as_of`
  - a one-line explanation

A reviewer can reproduce every number from the stored evidence alone.

**Change from section 9:** the unique key is (detector version, dimension, resolution,
bucket), without the primary metric. If late data changes which metric is primary, the
event is replaced rather than duplicated.

**Rescoring replaces.** Solar events are replaced across the whole window. Radio events
are replaced only in buckets that were actually scored, so late data that removes a
spike also removes its event. Reruns reproduce the same IDs and evidence (tested).

**Size:** a row with evidence is roughly 1–1.5 KB. At a few dozen events a day this
comes to about 10–30 MB a year. The calibration run should confirm the real event
rate before this is enabled in production.

## Running it

- **Worker:** with `RADIO_ATLAS_ANOMALIES_ENABLED=true`, which needs
  `RADIO_ATLAS_BASELINES_ENABLED=true` as well:
  - After each hourly rollup, the last 3 completed hours are rescored against the
    newest stored baselines with `as_of` on or before the bucket's day.
  - After each daily rollup, yesterday is scored at daily resolution. This runs
    before the baseline refresh, so yesterday is never part of its own baseline.
  - A failure is logged and retried on the next run. A run with missing baselines logs
    a warning.
- **Calibration and backfill:** baselines are recomputed as of each bucket's day, so
  results are reproducible.

  ```sh
  # Read-only report: events by type and severity, events per day, most flagged dimensions
  python -m app.analytics.anomalies.anomalies_cli --start 2026-11-21 --end 2026-12-19
  # Include candidates below the storage threshold
  python -m app.analytics.anomalies.anomalies_cli --start ... --end ... --all-candidates
  # Store (backfill), replacing earlier events in the window
  python -m app.analytics.anomalies.anomalies_cli --start ... --end ... --write
  ```

## Code map

| Module | Role |
| --- | --- |
| `config.py` | `ScoringConfig` / `DEFAULT_SCORING_CONFIG`: weights, severity bands, gates, Kp levels and version |
| `models.py` | `SignalEvidence`, `SolarContext`, `AnomalyCandidate`, `Severity`, `AnomalyType`, `Direction` |
| `scoring.py` | Pure evidence, composite, severity, classification and solar rules |
| `detection.py` | `score_window` (read-only) and `refresh_anomalies` (replace in window) |
| `persistence.py` | `anomaly_id` and `replace_anomalies` |
| `queries.py` | `load_stored_baselines` and `load_kp_readings` |
| `runtime.py` | `run_anomaly_scoring` worker step |
| `anomalies_cli.py` | Calibration report and backfill |

## Not in this story

- An API endpoint and timeline markers. The timeline marker contract
  (`Timeline_Data_Model.md`) maps these events in a later story.
- Linking events to source spots (Story 5.4). Raw spots only exist within the
  retention window, so the evidence is self-contained.
- Persistence across consecutive buckets as a severity booster. This is deferred until
  calibration shows whether one-bucket noise is a problem.
- Checking whether a station event is just its band being unusual. Station rollups are
  not split by band.
