# Radio Atlas / SolaraSphere Research Note

**Source brief:** November 13, 2026  
**Prepared:** December 4, 2026  
**Status:** Proposed roadmap additions; not yet implemented  
**Focus:** Flare-time absorption, HF Doppler residuals, path-aware graph modeling, and sporadic-E climatology

## Executive decision

Prioritize **flare-time TEC–detectability divergence** and **Doppler residual characterization** as extensions to the existing reachability/detectability and channel-observation work. Keep path-aware graph forecasting and sporadic-E climatology as scoped follow-on investigations. Do not treat missing PSK Reporter spots as verified non-reception.

The source brief identified four studies. The citations and links below are carried over from that brief; verify bibliographic metadata and access before committing downloaded PDFs or asserting quantitative results.

## Roadmap change summary

| ID (provisional) | Work item | Type | Priority | Depends on |
|---|---|---|---|---|
| RA-6.30 | Flare-time TEC vs HF detectability benchmark | Story / experiment | P1 | Story 6.17; solar/X-ray ingestion; observation quality |
| RA-6.31 | Doppler residual distribution evaluation | Story / experiment | P1 | Story 6.26; channel-observation schema |
| RA-6.32 | Path-aware graph forecasting feasibility | Research spike | P2 | Story 6.21; spatial provenance; reproducible baseline |
| RA-6.33 | Sporadic-E climatology observation model | Research spike / schema | P2 | Ionospheric observation provenance (6.20) |

*IDs are proposed to avoid colliding with the earlier 6.17–6.29 research additions; reconcile against the actual issue tracker before filing.*

---

## RA-6.30: Flare-time TEC vs HF detectability benchmark

**Research question:** When a flare increases TEC, can HF usability simultaneously decline due to D-region absorption, and does an absorption-aware model better explain reception outcomes than a TEC-only baseline?

**Research basis:** *Global Ionospheric Responses to Four X-Class Solar Flares in November 2025* (2026), https://doi.org/10.1029/2026SW005116

### Scope and implementation tasks

- [ ] Define an event manifest for the four November 2025 flares with UTC start/peak/end windows and source provenance.
- [ ] Retrieve available GOES X-ray irradiance, GNSS TEC, ionosonde foF2/hmF2/minimum echo frequency, and HF reception observations with explicit units and timestamps.
- [ ] Select daylight paths with adequate station-activity evidence; define matched quiet-time control windows and a comparison cohort.
- [ ] Produce PyRayHF geometric reachability predictions without allowing flare-time reception to influence the baseline.
- [ ] Add an optional absorption-context input, recording measurement geography, temporal separation, source, and uncertainty. Do not infer measured absorption solely from TEC.
- [ ] Compare TEC-only, reachability-only, and absorption-aware approaches using identical eligible observations.
- [ ] Stratify by band, solar zenith angle, path geometry, flare phase, and credible receiver activity.
- [ ] Publish reproducible plots showing TEC, foF2, irradiance, absorption indicators, and reception observations on a common timeline.

### Suggested data fields

```text
flare_event_id, event_phase, timestamp_utc
xray_flux_w_m2, tec_tecu, fof2_mhz, hmf2_km
minimum_echo_frequency_mhz, absorption_indicator, absorption_source
path_id, frequency_mhz, predicted_reachable, predicted_detectable
observation_status, receiver_activity_confidence
source_id, model_version, temporal_offset_s, spatial_offset_km
```

### Acceptance criteria

- At least one documented flare and quiet-time control can be replayed end to end.
- The report explicitly separates **TEC response**, **ray support**, **absorption context**, and **reception outcome**.
- Unknown receiver activity is excluded from binary negative labels.
- Baselines are compared on identical observation cohorts with uncertainty and sample counts reported.
- The report documents where flare-time data coverage is insufficient to support a conclusion.

### Tests

Unit-test UTC alignment, missing-value handling, event-window joins, and source provenance. Add integration fixtures for both positive reception and unknown reception state. Use event-held-out validation if enough independent flare events exist; do not overclaim generalization from a four-event case study.

---

## RA-6.31: Doppler residual distribution evaluation

**Research question:** Are HF Doppler residuals better modeled by heavy-tailed or time-of-day-dependent distributions than a single Gaussian error model?

**Research basis:** *Characterizing Ionospheric Variability Through HF Doppler Measurements: A Statistical and Numerical Ray Tracing Analysis* (2026), https://doi.org/10.3389/fspas.2026.1713968

### Tasks

- [ ] Extend the optional `HFChannelObservation` contract with Doppler shift, bandwidth, measurement uncertainty, cadence, and instrument/source provenance.
- [ ] Define a predicted Doppler observable only where the ray-tracing/model interface supports one; otherwise restrict the first phase to descriptive analysis of observed Doppler variability.
- [ ] Segment observations by daylight/nighttime, solar zenith angle, season, path, and geomagnetic activity.
- [ ] Fit and compare Gaussian, Student-t, Cauchy, and mixture/distributional alternatives where statistically appropriate.
- [ ] Evaluate held-out log likelihood, tail exceedance calibration, quantile coverage, and sensitivity to outliers.
- [ ] Produce a diagnostic report with distribution plots and recommendations for residual scoring.

### Acceptance criteria

- A reproducible analysis can compare candidate residual models without silently discarding outliers.
- Distribution comparisons include sample size, time stratification, and held-out performance.
- The pipeline distinguishes **observed Doppler variability** from **prediction residuals** when modeled Doppler is unavailable.

### Tests

Synthetic heavy-tail fixtures; daylight-boundary grouping; units; zero/low-variance windows; missing and irregular cadence; deterministic evaluation splits.

---

## RA-6.32: Path-aware graph forecasting feasibility

**Research question:** Does representing transmitter/receiver paths and changing observation locations as a graph add predictive value beyond tabular and spatial-grid baselines?

**Research basis:** *Forecasting Ionospheric Irregularities on GNSS Lines of Sight Using Dynamic Graphs With Ephemeris Conditioning* (2026 preprint), https://arxiv.org/abs/2604.18379

### Tasks

- [ ] Define graph candidates: TX, RX, path midpoint/corridor, ionosonde, GNSS/space-weather observations.
- [ ] Specify time-varying edges and provenance: proximity, shared path corridor, magnetic-local-time similarity, and observation freshness.
- [ ] Create a small historical graph dataset from existing Radio Atlas records, with explicit leakage controls.
- [ ] Compare persistence, tabular baseline, simple spatial model, and graph model on identical chronological and path-held-out splits.
- [ ] Measure calibration, precision-recall performance, runtime, and complexity.
- [ ] Produce a go/no-go decision rather than integrating a graph neural network by default.

### Acceptance criteria

- An architecture note documents graph schema, target definition, and train/test leakage risks.
- At least one non-graph baseline is implemented first.
- The report states whether any measured improvement justifies added operational complexity.

**Guardrail:** The paper forecasts GNSS ROTI irregularities; do not equate that target with HF reachability or reception probability.

---

## RA-6.33: Sporadic-E climatology observation model

**Research question:** Can the ionospheric observation pipeline preserve sporadic-E information without confusing E-region propagation with F-region skywave predictions?

**Research basis:** *Long-Term Trends in Sporadic E Critical Frequency Using Multi-Decadal Ionosonde Data* (2026), https://doi.org/10.1029/2026JA035764

### Tasks

- [ ] Inventory GIRO/ionosonde structured availability for foEs, station metadata, scaling confidence, and sporadic-E occurrence flags.
- [ ] Extend the observation schema with nullable `foes_mhz`, `sporadic_e_present`, `layer_type`, source, quality, and provenance fields.
- [ ] Build descriptive seasonal/local-time/latitude summaries for stations with adequate historical coverage.
- [ ] Keep sporadic-E observations separate from F2-layer model evaluation metrics.
- [ ] Document a later decision point for E-region propagation prediction; no immediate requirement to implement it.

### Acceptance criteria

- Sporadic-E measurements can be stored without overwriting foF2 or implying F-region reachability.
- Analyses disclose station coverage and sampling bias.
- The spike produces a recommendation on whether E-region propagation deserves a dedicated model track.

---

## Implementation order and integration

1. **P1 / now:** RA-6.30, using Story 6.17's separation of reachability from detectability and Story 6.19's spatial absorption provenance.
2. **P1 / parallel:** RA-6.31, once Story 6.26 can represent HF channel observations.
3. **P2 / after stable evaluation data:** RA-6.33, a low-risk schema/data-quality investigation.
4. **P2 / exploratory:** RA-6.32, only after the spatial metadata and evaluation baselines are stable.

### Suggested evaluation architecture

```text
Solar / ionospheric state ──> PyRayHF ──> geometric reachability
          │                                  │
          ├── flare/absorption context ───────┤
          ├── ionosonde / GNSS observations ──┤
          └── spatial + temporal provenance ─┤
                                             v
                          channel / detectability evaluation
                                             │
                         HF Doppler + PSK Reporter observations
                                             │
                                             v
                              stratified residual analysis
                                             │
                         future graph and E-region experiments
```

## Research folder additions

Recommend annotated Markdown records with DOI/arXiv link, abstract summary, methodology, limitations, datasets, and roadmap links. Add PDFs only if access and redistribution rights permit; do not commit publisher PDFs by default.

| Priority | Suggested path | Source | Why it belongs |
|---|---|---|---|
| **Core / add now** | `research/hf-propagation/2026-solar-flare-tec-absorption.md` | *Global Ionospheric Responses to Four X-Class Solar Flares in November 2025*; https://doi.org/10.1029/2026SW005116 | Directly motivates RA-6.30 and tests the distinction between TEC increase and HF detectability. |
| **Core / add now** | `research/hf-propagation/2026-hf-doppler-variability-ray-tracing.md` | *Characterizing Ionospheric Variability Through HF Doppler Measurements: A Statistical and Numerical Ray Tracing Analysis*; https://doi.org/10.3389/fspas.2026.1713968 | Informs RA-6.31 and robust channel-residual evaluation. |
| **Supporting / add** | `research/model-evaluation/2026-dynamic-graph-ionospheric-irregularities.md` | *Forecasting Ionospheric Irregularities on GNSS Lines of Sight Using Dynamic Graphs With Ephemeris Conditioning*; https://arxiv.org/abs/2604.18379 | Methodological input to RA-6.32; GNSS-to-HF transfer is unvalidated. |
| **Supporting / add** | `research/ionosphere-modeling/2026-sporadic-e-critical-frequency-trends.md` | *Long-Term Trends in Sporadic E Critical Frequency Using Multi-Decadal Ionosonde Data*; https://doi.org/10.1029/2026JA035764 | Supports RA-6.33 and future E-region climatology. |

### Suggested research record front matter

```yaml
---
title: "..."
year: 2026
source_url: "https://doi.org/..."
source_type: peer_reviewed_article # or preprint
status: to_review
research_tags: [hf-propagation, model-evaluation]
related_roadmap_items: [RA-6.30]
methodology: "..."
datasets: []
limitations: []
---
```

## Decisions and open questions

- **Decision:** Prioritize physically interpretable flare-time and Doppler evaluations over new production ML models.
- **Decision:** Store observation provenance and uncertainty rather than presenting inferred physical measurements as observed facts.
- **Open:** Which historical HF reception paths have credible receiver-activity coverage during the November 2025 flares?
- **Open:** Is there accessible raw Doppler data suitable for reproducible evaluation, or will a new beacon ingest be required?
- **Open:** Are foEs measurements available in the existing ionosonde provider contracts?
- **Open:** Can a graph model outperform simpler path-aware feature engineering on genuinely held-out paths?

## Definition of done for the research-note backlog

- [ ] Four items triaged and linked to existing roadmap dependencies.
- [ ] Four annotated source records added under `research/` after metadata verification.
- [ ] P1 experimental datasets and licensing/access limitations documented.
- [ ] Evaluation and uncertainty metrics agreed before model development.
- [ ] No overlap or collision with existing GitHub issue identifiers.
