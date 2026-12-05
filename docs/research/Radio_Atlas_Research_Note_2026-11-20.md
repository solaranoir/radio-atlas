# Radio Atlas / SolaraSphere Research Note

**Source brief:** November 20, 2026  
**Prepared:** December 4, 2026  
**Status:** Proposed roadmap additions; not yet implemented  
**Theme:** Preserve multiple plausible HF ray paths and use independent observations to discriminate among them.

## Executive decision

Prioritize **multimode ray-path candidate preservation** and a **TEC-constrained electron-density perturbation benchmark**. Follow with a cross-observable lag-analysis spike. Keep the uncertainty-gated modulation-classification experiment on the separate SolaraSignal track. Do not treat a missing PSK Reporter spot as proof that a ray path was unavailable.

## Proposed roadmap changes

### RA-6.30 — Preserve multimode ray-path candidates (P1)

**Research:** Li et al., *HF Single-Station Localization via Multimode Ray Tracing and Time-Frequency Information Fusion* (2026). https://arxiv.org/abs/2610.13560

**Hypothesis:** Retaining all physically plausible ray solutions, rather than selecting one best path at ingestion, improves the interpretability and physical consistency of propagation evaluations.

**Epic:** Candidate-aware ray prediction and evaluation.

**Stories and tasks**

- Define a versioned `RayPathCandidate` schema with `prediction_run_id`, `candidate_id`, `frequency_mhz`, `hop_count`, `reflection_layer`, `magnetoionic_mode` (nullable), `launch_elevation_deg`, `ground_intercepts`, `apex_height_km`, `path_geometry`, `solver_status`, and model/version metadata.
- Refactor the PyRayHF adapter to return a candidate collection without discarding alternatives; preserve solver failures and truncation reasons.
- Implement a candidate comparison interface across time windows and frequencies; do not imply scores are probabilities without calibration.
- Add persistence and migration tests for zero, one, and multiple candidates per prediction.
- Add evaluation modes: single-best candidate baseline, any-valid-candidate reachability, and temporally consistent candidate selection.
- Expose candidate count, mode, and uncertainty in API results; defer map/UI rendering until contracts stabilize.

**Acceptance criteria**

- One TX/RX/frequency/time prediction can persist multiple candidates reproducibly.
- Candidate-specific geometry and model metadata survive storage and retrieval.
- Evaluation reports single-path and multi-candidate outcomes separately.
- An ambiguous prediction is reported as ambiguous, not forced into one explanation.

**Tests:** Unit tests for serialization and candidate ordering; integration tests for PyRayHF adapter and PostgreSQL persistence; replay tests with fixed solver/model versions; boundary tests near MUF and at day/night transitions.

**Dependencies:** Existing PyRayHF adapter, path geometry schema, observation time alignment, Story 6.18 sensitivity work.

### RA-6.31 — TEC-constrained electron-density perturbation benchmark (P1)

**Research:** Mahmoudian et al., *Ionospheric Characterization Over Iran Using Multi-Frequency IMB HF Transmitters and Global WSPRNET Reception* (2026). https://doi.org/10.1029/2025SW004917

**Hypothesis:** Physically constrained changes to electron-density profiles improve the agreement of ray geometry and frequency-dependent reception with independent observations during disturbed periods.

**Stories and tasks**

- Create a reproducible historical storm-event fixture (initial candidate: November 2025), with explicit provenance and availability checks for WSPR, TEC, and ionospheric-state data.
- Implement an `ElectronDensityScenario` contract for baseline IRI and perturbed profiles, recording input data, constraints, parameter deltas, and model version.
- Generate controlled profile variants (gradients/tilts where supported), holding TX/RX, timestamp, frequency, and solver settings constant.
- Execute PyRayHF for all scenarios and persist candidate geometries and predicted reachability.
- Compare against multi-frequency WSPR reception and independent TEC observations; explicitly distinguish model-fitting data from held-out evaluation data.
- Stratify residuals by frequency, local time, storm phase, path geometry, and source network.

**Acceptance criteria**

- Runs can be replayed from saved scenario parameters and input-data versions.
- Reports show baseline versus perturbed-model performance, with out-of-sample evaluation.
- No WSPR/FT8 cross-network comparison silently assumes identical receiver sensitivity or reporting coverage.
- Improved TEC agreement alone is not reported as improved HF reception prediction.

**Tests:** Unit tests for perturbation bounds and coordinate conventions; integration tests for scenario execution; leakage tests for train/evaluation splits; reproducibility checks.

**Dependencies:** Electron-density profile generation, Story 6.18 B0/B1 work, observation provenance and data quality (Story 6.20), candidate persistence (RA-6.30).

### RA-6.32 — Cross-observable time-lag analysis (P2 research spike)

**Research:** Xiong et al., *HF Doppler and TEC Responses During the November 2025 Geomagnetic Storm* (2026). https://doi.org/10.1029/2026JA035326

**Hypothesis:** TEC, foF2/hmF2, and HF Doppler responses can have different onset times, so fixed-window aggregation can conceal meaningful physical relationships.

**Stories and tasks**

- Preserve source-native timestamps, cadence, time zone, uncertainty, and interpolation flags.
- Build a normalized event timeline for TEC, foF2, hmF2, HF Doppler, and geomagnetic context.
- Implement configurable lagged cross-correlation and event-onset comparison, with minimum coverage rules.
- Include controls for autocorrelation, missing observations, nonstationarity, and multiple-lag testing.
- Produce a storm-event report showing lag estimates, uncertainty, and cases where no stable lag can be inferred.

**Acceptance criteria:** Analysts can compare zero-lag and lag-aware associations without overwriting raw timestamps; uncertainty and missing-data limitations appear in the report.

**Dependencies:** Story 6.26 channel-observation schema, event metadata, and ionospheric observation provenance.

### SS-6.33 — Uncertainty-gated modulation classifier (P2, SolaraSignal only)

**Research:** Safak et al., *An Uncertainty-Driven Hybrid Deep Learning Approach for Broad-Coverage RF Modulation Recognition* (2026). https://arxiv.org/abs/2608.00796

**Hypothesis:** A fast first-stage classifier with calibrated uncertainty can route only difficult IQ samples to a more expensive second-stage model, improving compute/accuracy tradeoffs.

**Stories and tasks**

- Establish a single-model baseline with per-class and per-SNR metrics.
- Implement a first-stage classifier with uncertainty estimates and configurable escalation threshold.
- Evaluate a second-stage model only on escalated samples.
- Measure end-to-end accuracy, macro-F1, calibration, escalation rate, p95 latency, and memory/compute cost.
- Test on held-out **real HF IQ recordings** as well as simulated data; inspect FSK-family confusion.

**Acceptance criteria:** Demonstrate a reproducible accuracy/latency tradeoff against the baseline, or record a no-go decision. Do not present simulated-data performance as over-the-air validation.

**Dependency:** SolaraSignal dataset and SigMF annotation pipeline. This item should not block Radio Atlas propagation work.

## Sequencing and implementation checkpoints

| Order | Item | Deliverable | Exit gate |
|---|---|---|---|
| 1 | RA-6.30 | Candidate schema, adapter, persistence, evaluation modes | Multiple candidates replay consistently |
| 2 | RA-6.31 | Controlled electron-density scenarios and comparison report | Held-out benchmark versus IRI baseline |
| 3 | RA-6.32 | Event timeline and lag-analysis notebook/report | Reproducible lag estimates with uncertainty |
| Parallel | SS-6.33 | Two-stage modulation-classifier benchmark | Real-IQ generalization and compute comparison |

**Cross-cutting guardrails:** Version all models and inputs; keep source provenance; distinguish geometric reachability, predicted detectability, and reported reception; retain ambiguous/unknown outcomes; prevent observation leakage across experiments.

## Suggested repository research library

```text
research/
  hf-propagation/
    2026-li-multimode-hf-localization.md
    2026-mahmoudian-wspr-tec-storm-propagation.md
  model-evaluation/
    2026-xiong-hf-doppler-tec-storm-lag.md
  signal-classification/
    2026-safak-uncertainty-gated-modulation-recognition.md
```

### Add now: Core Radio Atlas papers

1. **Li et al. (2026)**, *HF Single-Station Localization via Multimode Ray Tracing and Time-Frequency Information Fusion*. https://arxiv.org/abs/2610.13560  
   **Why:** Core rationale for candidate-aware ray tracing and multi-frequency/time disambiguation. **Roadmap:** RA-6.30. **Folder:** `hf-propagation/`.
2. **Mahmoudian et al. (2026)**, *Ionospheric Characterization Over Iran Using Multi-Frequency IMB HF Transmitters and Global WSPRNET Reception*. https://doi.org/10.1029/2025SW004917  
   **Why:** Directly relevant multi-frequency HF observation plus ionospheric-state perturbation methodology. **Roadmap:** RA-6.31. **Folder:** `hf-propagation/`.
3. **Xiong et al. (2026)**, *HF Doppler and TEC Responses During the November 2025 Geomagnetic Storm*. https://doi.org/10.1029/2026JA035326  
   **Why:** Evidence motivating source-native timing and lag-aware residual evaluation. **Roadmap:** RA-6.32. **Folder:** `model-evaluation/`.

### Add to SolaraSignal track

4. **Safak et al. (2026)**, *An Uncertainty-Driven Hybrid Deep Learning Approach for Broad-Coverage RF Modulation Recognition*. https://arxiv.org/abs/2608.00796  
   **Why:** Useful architecture and benchmark design for uncertainty-gated inference. **Roadmap:** SS-6.33. **Folder:** `signal-classification/`. **Caveat:** simulated-data evaluation needs independent real-HF validation.

### Annotation template for each paper

```yaml
---
title: ""
authors: []
year: 2026
source_url: ""
doi_or_arxiv: ""
tags: []
related_backlog: []
priority: core
verification_status: metadata_to_verify
---
```

Under the front matter, capture **research question**, **methods/data**, **key result**, **limits**, **Radio Atlas relevance**, **experiment to reproduce**, and **decision made**. Link to publisher/preprint rather than committing copyrighted full-text PDFs without redistribution rights.

## Research decision

**Build the candidate-preserving ray-path interface first.** It makes subsequent electron-density perturbation experiments more informative and avoids baking a single-path assumption into the database. Next, test profile perturbations against held-out multi-frequency observations. Lag analysis and classifier routing are worthwhile follow-ons, but should not interrupt the core propagation validation pipeline.

*Editorial note: This document translates the November 20 brief into engineering proposals. Paper-specific findings should be checked against full text before using numerical results or scientific claims in a formal publication.*
