# Anomaly Detection Test Plan

Phase 3 Story 7.2, extending the Story 5.5 test inventory. Covers baselines
(Story 5.2), scoring and storage (Story 5.3) and the API (Story 5.4). The
pipeline is diagrammed in
[`Analytics_Replay_Sequence_Diagrams.md`](../../../docs/architecture/Analytics_Replay_Sequence_Diagrams.md#anomaly-detection-pipeline);
the method is in [`Anomaly_Detection.md`](../architecture/Anomaly_Detection.md),
[`Anomaly_Baselines.md`](../architecture/Anomaly_Baselines.md) and
[`Anomaly_Scoring.md`](../architecture/Anomaly_Scoring.md). All anomaly tests
run in the default backend suite, with no extra markers.

## Scope

| Area | Code |
|---|---|
| Baselines | `app/analytics/anomalies/baseline.py`, `robust.py`, `service.py` |
| Scoring and detection | `scoring.py`, `detection.py`, `config.py` |
| Storage | `persistence.py` (baseline sets, event replacement) |
| Scheduling | `runtime.py` (hourly and daily scoring, daily baseline refresh) |
| API and source links | `app/api/routes/anomalies.py`, `sources.py`, `queries.py` |
| Evaluation tooling | `evaluation/`, `anomalies_cli.py` |

## Risks

| Risk | Consequence | Guarded by |
|---|---|---|
| False positives on normal daily and weekly swings | Users stop trusting markers | Stable-data budget of 0.1 stored events per day |
| Outages scored as activity drops | Fake "blackout" events | Outage hours never scored |
| Partial ingestion looks like a global drop | Fake all-band events | Ingestion gate (suppresses true all-band drops too, #102) |
| A day included in its own baseline | Events hidden by their own data | Score-before-refresh ordering; causality test |
| Rescoring duplicates events, or a run without baselines erases them | Duplicate or vanished markers | Idempotent rescoring with stable IDs; missing-baseline test |
| Late data no longer supports an event | Stale markers stay | Late-data-removes-event test |
| Event linked to the wrong spots or readings | Misleading detail popovers | Source-link API tests |
| Thresholds not calibrated on real data | Real openings missed or over-flagged | Sensitivity table below; real-data run pending (#98, #99) |

## Inventory

| Roadmap task | Tests |
| --- | --- |
| Unit tests for baseline calculation | `tests/unit/analytics/anomalies/test_baseline.py`, `test_robust.py`; integration: `tests/integration/analytics/test_anomaly_baselines.py` |
| Unit tests for scoring logic | `tests/unit/analytics/anomalies/test_scoring.py` (evidence, composite, severity and agreement, gates, solar G-scale, versioning), `test_runtime.py` (worker ordering and gating) |
| Test against known anomalies | `tests/unit/analytics/anomalies/evaluation/test_pipeline.py` (labelled scenarios through the shipped detector); integration: `tests/integration/analytics/test_anomaly_detection.py` (opening and storm through the database); real data: see below |
| False-positive rate on stable data | `test_pipeline.py::test_stable_data_produces_no_stored_events` (three seeds, budget ≤ 0.1 stored events/day across 8 band/mode series) |
| API | `tests/unit/api/test_anomalies.py`, `tests/integration/analytics/test_anomaly_api.py` |

The Story 5.1 method comparison (`evaluation/`, with tests under
`tests/unit/analytics/anomalies/evaluation/`) compares candidate methods at an
equal alert budget. `evaluation/pipeline.py` tests what ships instead: Story 5.2
baselines and Story 5.3 scoring, severity, gates and storage threshold. It calls
the same functions the worker uses and recomputes baselines as of each day from
earlier buckets only.

## Acceptance properties (asserted)

- **Stable data:** no more than 0.1 stored radio events per scored day. The data
  has diurnal and weekly swings, Poisson noise and two sparse bands. Measured: 0
  on every seed.
- **Strong single-band events:** a 12× opening and a 95% drop are found on the
  right band, in the right direction, with no other events in three weeks.
- **Outages:** hours with no data on any band are never scored.
- **All-band drop:** a 95% drop on every band is suppressed by the ingestion gate
  (`Anomaly_Detection.md` §11). It can't be told apart from partial ingestion yet.
  See #102.
- **Determinism and causality:** the same input gives identical output, and
  changing data after a bucket never changes that bucket's result.

## Sensitivity on synthetic data (reported, not asserted)

Measured with `DEFAULT_SCORING_CONFIG` (`composite-v1`), seed 3:

| Injected event | Detected | Severity |
| --- | --- | --- |
| 10m opening ×12 (3 h) | yes | minor |
| 20m drop ×0.05 (2 h) | yes | minor (info on 20m CW) |
| All-band drop ×0.05 (2 h) | no | suppressed by the ingestion gate |
| 20m opening ×6 (3 h) | no | – |
| 15m opening ×3 (3 h) | no | – |
| All-band dip ×0.4 (3 h) | no | – |

This follows from the provisional thresholds. In `log1p` space a busy band's MAD
is far below the 0.5 floor, so `scale = 0.5`. A signal (`|z| ≥ 3`) then needs
`|ln ratio| ≥ 3 × 0.5 / 0.6745 ≈ 2.2`, which is a surge of about 9× or a drop to
about 11%. Major needs a score of 0.65 (z ≈ 3.9, about 18×), and critical needs
0.85 (about 40×). Real PSK Reporter openings may well exceed these, but moderate
openings and dayside blackouts (which halve global activity rather than end it)
would not be flagged. Calibration (#98) must check this on real data before
anomalies are enabled.

Synthetic results check behavior. They are not evidence about real PSK Reporter
activity.

## Real-data run (pending data; #98, #99)

```sh
# Known events from a curated CSV (start,end,label,band) plus Kp >= 5 windows
python -m app.analytics.anomalies.anomalies_cli --start 2026-11-21 --end 2026-12-19 \
    --events-csv known_events.csv --kp-events
# Add --all-candidates to include events below the storage threshold
```

The report adds recall per known event, with the highest severity found, and the
number of radio events outside any known event per day. On a quiet, curated
stable window, that number is the false-positive rate. Solar events are
excluded from both numbers because they come from domain thresholds. Kp storm
windows treat each reading as covering the next three hours, so with the
1-minute Kp feed the windows run up to three hours past the last storm-level
reading.

## Gaps

- **Not calibrated on real data.** Sensitivity is measured on synthetic data
  only. The real-data run above is pending until enough history has
  accumulated (#98, #99). Anomalies stay disabled in production until then.
- **True all-band drops are suppressed** by the ingestion gate; they can't yet
  be told apart from partial ingestion (#102).
- **Volume is not tested.** Scoring reads the rollups for a three-hour window;
  its cost at production volume is not measured in CI.

## How to run

```sh
set -a; . ./.env.example; set +a
docker compose -p radio-atlas-anomalies -f docker-compose.replay-tests.yml run --build --rm tests \
  /bin/sh -ec 'alembic upgrade head && pytest -q tests/unit/analytics/anomalies tests/unit/api/test_anomalies.py \
    tests/integration/analytics/test_anomaly_baselines.py tests/integration/analytics/test_anomaly_detection.py \
    tests/integration/analytics/test_anomaly_api.py tests/integration/analytics/test_anomaly_evaluation_source.py'
docker compose -p radio-atlas-anomalies -f docker-compose.replay-tests.yml down --volumes
```

## Exit criteria

- All tests above pass in Docker and in backend CI.
- The stable-data budget and the known-event scenarios keep passing after any
  change to `config.py` thresholds, which also bumps the detector version.
- Before enabling anomalies in production: the real-data run reports recall on
  known events and a false-positive rate within the budget.
