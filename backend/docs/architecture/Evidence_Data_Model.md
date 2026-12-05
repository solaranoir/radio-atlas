# Evidence Data Model

Phase 4 Story 1.1 defines the evidence the AI layer may cite. ADR-004 requires
every AI-generated statement to trace back to identified evidence, and every
piece of evidence to trace back to source observations. This document is the
contract for `app/ai/evidence/models.py`. Story 1.2 retrieves evidence, Story
1.3 scores and ranks it, and Epic 4 generates QSO Stories that cite it.

## Decision record

Evidence is a small, typed, self-contained fact written by our own code:
a plain-language statement, the numbers behind it, the record it was read
from, and the exact raw-observation filter behind that record. Bundles are
built when a story is requested and stored with the story (Story 4.2); this
story adds no database table.

Existing artifacts informing this decision:

- [Anomaly API](../api/Anomaly_API.md): the `source_observations` link (kind,
  half-open window, filters, `retained`), reused here unchanged in meaning.
- `app/analytics/anomalies/sources.py`: the filters each rollup is built from.
- [Analytics aggregation schema](Analytics_Aggregation_Schema.md): rollups are
  exact aggregates of spots and are kept after raw spots expire.
- [ADR-011](../../../docs/adr/adr-011.md): every item reaches the model, so
  bundle size bounds prompt cost.

Alternatives considered:

- **Copy the source spots into each bundle.** Exact, but a busy hour has up to
  a million spots. Linking by filter costs nothing, and the anomaly API already
  works this way.
- **Free-form JSON per evidence type.** Flexible, but citations, grounding
  checks and the UI would each need to know every shape. One typed model with
  `metrics` keeps them generic.
- **Hand the model rollup rows directly.** Leaves units, expectations and
  confidence implicit, and the model would have to word facts itself, which is
  where unsupported claims start.

## Evidence

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | `ev_` + 16 hex digits | Stable citation id; derived, see below |
| `kind` | `band_activity`, `station_activity`, `path_activity`, `solar_condition`, `statistic`, `anomaly` | What the fact describes |
| `statement` | string, 1–500 characters | The fact in plain language, written by code from `metrics` |
| `window_start`, `window_end` | UTC timestamps | Half-open interval the fact covers |
| `metrics` | at least one `EvidenceMetric` | The numbers behind the statement |
| `source` | one of the sources below | The record the fact was read from |
| `observations` | `ObservationLink` | The raw observations behind it |
| `confidence` | `EvidenceConfidence` | How complete and reliable the data is |

`tier` (not stored) places an item in ADR-004's hierarchy: `observed` for raw
observations and rollups, which are exact aggregates of measurements, and
`modeled` for statistics and anomalies, which involve baselines, scores or
correlations. The UI uses it to label evidence.

### Metrics

| Field | Type | Meaning |
| --- | --- | --- |
| `name` | snake_case string, unique within the item | For example `observation_count`, `kp_max` |
| `value` | number, string, boolean or null | The measured or modeled value |
| `unit` | string or null | For example `dB`, `MHz` |
| `expected` | number or null | The baseline expectation, when the fact is a comparison |

### Sources

| `type` | Extra fields | Read from |
| --- | --- | --- |
| `observations` | none | Raw `spots` or `solar_conditions` rows |
| `rollup` | `table`, `bucket_start`, `bucket_end` | One or more consecutive `analytics_band_*` or `analytics_station_*` buckets, `bucket_end` exclusive |
| `statistic` | `statistic` (`bands`, `stations`, `solar_correlation`), `params` | The statistics engine |
| `anomaly` | `anomaly_id`, `detector_version` | A stored anomaly event |

### Tracing to source observations

Every item has an `observations` link, whatever its source. The link has the
same meaning as the anomaly API's `source_observations`:

| Field | Meaning |
| --- | --- |
| `kind` | `spots` or `solar_conditions` |
| `start_time`, `end_time` | Half-open window; must cover the evidence window |
| `filters` | Spots: any of `band`, `mode`, `sender`, `receiver`, or `callsign` with `direction`. Solar: `observation_type` only |
| `retained` | False once the rows have aged out of raw storage |

| Source | Link filter |
| --- | --- |
| Band rollup | `band` and `mode`, as `analytics_band_*` |
| Station rollup | `callsign` and `direction`, as `analytics_station_*` |
| Path between two stations | `sender` and `receiver` |
| Anomaly | The event's `source_observations` filter |
| Solar reading | `observation_type` |

Raw spots are kept for 3 days in production, while rollups and anomalies are
kept indefinitely. When `retained` is false the link resolves to an empty or
partial list, and the item's statement and metrics are the record. This is
the anomaly API's rule, so the two never disagree.

### Ids

`id` is `ev_` followed by the first 16 hex digits of a SHA-256 over the item's
identity: `kind`, window, `source` and the link without `retained`. Values are
left out, so the same fact keeps its id when late data changes a count, and a
story's citations stay valid across rebuilds. Leave `id` empty to derive it. A
supplied id must match, which catches edited or corrupted stored evidence.

## Confidence

| Field | Meaning |
| --- | --- |
| `level` | `high`, `medium` or `low`: the indicator ADR-004 requires in every AI panel |
| `sample_count` | Observations the fact rests on |
| `coverage` | Share of the window with data, 0–1 (ingestion gaps lower it) |
| `baseline_quality` | For comparisons against an anomaly baseline: `sufficient`, `sparse` or `degenerate` |
| `reasons` | Short explanations for any downgrade |

Retrieval sets `level` from these fields (see Retrieval below). In general: `high` means a complete
window with enough observations and, for comparisons, a sufficient baseline;
`medium` means partial coverage or a sparse baseline; `low` means few
observations, a degenerate baseline or large gaps. A story must not state a
low-confidence fact without saying it is uncertain (Story 4.3).

## Bundles

| Field | Meaning |
| --- | --- |
| `schema_version` | Version of this contract, currently `1` |
| `subject` | What the bundle explains: an `anomaly` (needs `anomaly_id`), a `window`, or a `path` (needs `sender` and `receiver`), with a time range and optional `band`, `mode`, `callsign` |
| `items` | Evidence in ranked order, most relevant first; at most 40 |
| `gaps` | Evidence looked for and not found, with a reason, so a story can say what is unknown |
| `builder_version` | Version of the code that built the bundle |
| `built_at` | When it was built |

Ids must be unique within a bundle. `get(id)` resolves a citation and raises
`KeyError` for an id the bundle does not contain, which is the first grounding
check (Story 4.3).

The 40-item cap bounds prompt size. The example items are 485 and 701
characters as compact JSON, roughly 120–250 tokens each depending on how
JSON tokenizes, so a full bundle is about 5,000–10,000 input tokens. ADR-011's
estimate assumes 6,000; at 10,000 a Haiku 5.5 story still costs about
$0.002. Prompt templates (Epic 3) can render items more compactly than JSON.

### Fingerprint

`fingerprint()` is a SHA-256 over the schema and builder versions, the
subject, each item's id, statement, metrics and confidence in order, and the
gaps. It leaves out `built_at` and `retained`. It changes only when the facts
or their ranking change, so it is the cache key for generated stories: a
story generated from a bundle with the same fingerprint is still correct.

## Retrieval

Story 1.2 (`app/ai/evidence/retrieval.py`). `EvidenceRetriever(session).retrieve(subject)`
returns every relevant item it finds, unranked, plus gaps. Ranking (below)
orders and selects them into a bundle. Retrieval only reads, and calls no model.

Windows of up to 48 hours read hourly rollups; longer windows read daily
rollups. Rollup windows are widened to whole buckets, and each item's window
says exactly what it covers. Daily rollups exist only for finished days, so a
long window that includes today shows lower `coverage`.

| Step | Source | Scope | Items | Gap when |
| --- | --- | --- | --- | --- |
| Anomalies | `anomaly_events` (current detector version) | The subject's event first; then up to 10 overlapping events for the subject's band and mode, its callsigns, or the Sun | `anomaly` | — (an unknown `anomaly_id` raises `SubjectNotFoundError`) |
| Band activity | Band rollups | Subject's band and mode if given, otherwise all | `band_activity` per band and mode | No band activity |
| Band statistics | Statistics engine | One bucket, with band and mode | `statistic`: count against the previous 24 hours (or 7 days) | — |
| Station activity | Station rollups | Subject's `callsign`, `sender` and `receiver`, all bands | `station_activity` per callsign and direction | A callsign with no activity |
| Path | Raw spots | `path` subjects of one hour or less, both directions | `path_activity` per direction | Longer window, aged-out spots, a timeout or no reports |
| Solar | `solar_conditions` | Kp from 3 hours before the window, solar flux from 1 day before | `solar_condition` per type | No readings |

The path step is the only raw-spot scan. It is limited to one hour because
the production database has 0.1 CPU, and runs in a savepoint so a statement
timeout becomes a gap rather than an error.

Unique sender, receiver and counterparty counts cannot be summed across
buckets. Over several buckets they are reported as the busiest bucket's value,
with metric names such as `peak_hourly_unique_sender_count`.

Retrieval sets the confidence level from data sufficiency:

| Lowered to | When |
| --- | --- |
| `low` | Fewer than 20 observations (2 for a path), under 50% coverage, or a degenerate baseline |
| `medium` | Fewer than 200 observations (3 for a path), under 90% coverage, or a sparse baseline |

## Ranking

Story 1.3 (`app/ai/evidence/ranking.py`).
`build_bundle(retrieval, built_at=...)` scores every item, drops duplicates,
and keeps the best 40 in rank order. It is deterministic: the same retrieval
gives the same bundle and fingerprint.

**Relevance** (0–1) is the product of:

| Factor | Values |
| --- | --- |
| Kind weight, by subject type | Anomaly subject: anomaly 1.0, statistic 0.9, band 0.85, others 0.7. Window: anomaly 1.0, band 0.9, statistic, station and path 0.8, solar 0.7. Path: path 1.0, station 0.85, anomaly 0.8, band and statistic 0.7, solar 0.6 |
| Scope | 1 for the subject's exact band, mode and stations; × 0.75 for each one the item is broader than; 0.3 for a different band, mode or station; 1 for solar readings, which affect every path |
| Time | Share of the shorter of the item's and subject's windows that overlaps the other, at least 0.1 |
| Notability | 0.6 + 0.4 × salience: the anomaly score; distance from the expected value (a fourfold change is fully notable); report volume on a log scale, at most 0.5 (reached at 100,000), because being busy is ordinary; or Kp / 9. 0.5 when none applies |

**Reliability** (0–1) is the source weight (raw observations and rollups 1.0,
statistics 0.9, anomalies 0.85) times the confidence weight (high 1.0,
medium 0.7, low 0.4).

Items are ordered by relevance × reliability, ties by id. The subject's own
anomaly is always first.

**De-duplication** keeps the higher-ranked of two items with the same id, or
two items on the same observations (kind, window and filters) where one
states only metric values the other already states.

**Selection** takes items in rank order up to 40, but any one kind fills at
most half the places while other kinds wait. Held-back items fill any places
left over, in rank order, so a bundle is only short of 40 when retrieval
found fewer items.

Bundles record `builder_version` as `retrieval-2+ranking-2`. Changing either
part changes every fingerprint, so stories are regenerated rather than served
against evidence they were not written from.

## Example

```json
{
  "schema_version": "1",
  "subject": {
    "type": "anomaly",
    "start_time": "2026-11-20T14:00:00Z",
    "end_time": "2026-11-20T15:00:00Z",
    "anomaly_id": "6f1c0a52-8d3e-5b7a-9c41-2e8f0d6b3a17",
    "band": "20m",
    "mode": "FT8"
  },
  "items": [
    {
      "id": "ev_3f6dcbb45e2c190f",
      "kind": "band_activity",
      "statement": "20m FT8 had 41,230 reports from 1,812 senders, 14:00-15:00 UTC.",
      "window_start": "2026-11-20T14:00:00Z",
      "window_end": "2026-11-20T15:00:00Z",
      "metrics": [
        {"name": "observation_count", "value": 41230, "expected": 28900.0},
        {"name": "unique_sender_count", "value": 1812},
        {"name": "snr_avg_db", "value": -11.4, "unit": "dB"}
      ],
      "source": {
        "type": "rollup",
        "table": "analytics_band_hourly",
        "bucket_start": "2026-11-20T14:00:00Z",
        "bucket_end": "2026-11-20T15:00:00Z"
      },
      "observations": {
        "kind": "spots",
        "start_time": "2026-11-20T14:00:00Z",
        "end_time": "2026-11-20T15:00:00Z",
        "filters": {"band": "20m", "mode": "FT8"},
        "retained": true
      },
      "confidence": {"level": "high", "sample_count": 41230, "coverage": 1.0, "reasons": []}
    },
    {
      "id": "ev_ef5988c34a0e1719",
      "kind": "solar_condition",
      "statement": "Kp reached 7 (G3 storm) at 14:40 UTC.",
      "window_start": "2026-11-20T14:00:00Z",
      "window_end": "2026-11-20T15:00:00Z",
      "metrics": [{"name": "kp_max", "value": 7.0}],
      "source": {"type": "observations"},
      "observations": {
        "kind": "solar_conditions",
        "start_time": "2026-11-20T14:00:00Z",
        "end_time": "2026-11-20T15:00:00Z",
        "filters": {"observation_type": "kp_index"},
        "retained": true
      },
      "confidence": {"level": "high", "sample_count": 2, "reasons": []}
    }
  ],
  "gaps": [
    {"kind": "station_activity", "reason": "No station rollups for this hour."}
  ],
  "builder_version": "evidence-builder-1",
  "built_at": "2026-11-20T15:05:00Z"
}
```

Null fields are omitted here; serialized bundles include them.

## Tests

`tests/unit/ai/evidence/test_evidence_models.py` covers id derivation and
stability, rejection of mismatched ids, UTC normalization, observation-link
rules, subject rules, citation lookup, the item cap and duplicate ids,
fingerprint stability, and JSON round trips.
`tests/integration/analytics/test_evidence_retrieval.py` covers retrieval
against a database: scoping by anomaly, band and callsign, both directions of
a path, gaps for missing, aged-out or oversized requests, and that every
spot-based item's link resolves to exactly the observations it counts. It
also builds and checks a ranked bundle. `tests/unit/ai/evidence/test_ranking.py`
covers each scoring factor, pinning, determinism, de-duplication, the kind
share in selection, and bundle building. `tests/unit/ai/evidence/test_retrieval_helpers.py`
covers time scoping, confidence levels, wording, and which anomalies count as
related.

`tests/integration/analytics/test_evidence_scenarios.py` seeds scenarios
modelled on real event types and checks the bundle a story would get:

| Scenario | Checks |
| --- | --- |
| G4 storm blackout on 20m | The drop is first; the storm is in the top three; the statistic reads "0.075 times the average"; 40m stays out of scope |
| Busy hour, 50 band and mode pairs, a 10m opening | 40 items; the opening is in the top five; both solar readings are kept; the 13 dropped items are the quietest bands |
| Week-old path, raw spots aged out | Rollups, anomalies and Kp are still retrieved with `retained` false; the path is a gap; the two stations outrank the band |
| Sparse data | Low coverage and few reports give low confidence with reasons; a flat baseline makes its anomaly low; missing solar readings are gaps |
| Three days without daily rollups | No items, only gaps, and no errors |

The storm and busy-hour scenarios set three of the ranking weights: solar
readings are not marked down for scope, report volume gives at most half the
notability of a real deviation, and anomalies lead window subjects.
