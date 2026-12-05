# Radio Atlas / SolaraSphere Research Note

**Research brief:** November 27, 2026  
**Status:** Proposed roadmap additions  
**Scope:** Numerical uncertainty, adaptive temporal sampling, spatial propagation uncertainty, and RF classification

## 1. Research decision

Establish the numerical error budget of the existing IRI/PyRayHF experiment before training residual-correction models. Preserve physical uncertainty, numerical uncertainty, propagation-mode ambiguity, and observational uncertainty as distinct concepts. The following story identifiers are provisional and should be reconciled with the repository backlog before issue creation. This note derives from the November 27 brief; bibliographic claims and software compatibility have not been independently reverified.

## 2. Story 6.30: Electron-density interpolation benchmark (P1)

**Research basis:** Li et al., RTM-GD ray tracing [R1].

**Hypothesis:** Interpolation and integration choices materially affect predicted ray geometry even when the underlying electron-density field is unchanged.

### Tasks
- Audit PyRayHF's supported grid formats, interpolation methods, gradient evaluation, and solver controls. Do not assume alternative interpolators are exposed.
- Freeze a versioned baseline with fixed electron-density field, TX/RX geometry, frequency, launch angles, propagation mode and timestamp.
- Construct analytic smooth-density fixtures and sampled grids at multiple horizontal and vertical resolutions.
- Compare supported linear, cubic and continuously differentiable interpolation approaches where feasible; isolate unsupported methods in a research harness.
- Sweep grid spacing and integration tolerance independently; use a refined reference solution and test convergence.
- Measure ground intercept error, group-path length, group delay, apex height, hop count, reachability agreement, runtime and memory.
- Record failed rays, boundary handling, nonphysical negative densities and solver termination reasons. Never silently drop failed runs.
- Produce a reproducible benchmark report with quiet, disturbed, near-MUF and terminator cases.

### Proposed experiment metadata
```yaml
experiment_id: string
physical_model_version: string
density_grid_hash: string
interpolation_method: string
horizontal_spacing_km: number
vertical_spacing_km: number
integration_tolerance: number
solver_version: string
launch_configuration_id: string
runtime_ms: number
termination_status: string
reference_run_id: string
```

### Acceptance criteria
- Identical physical inputs are used across numerical variants.
- Numerical error and convergence are reported separately from observed-reception residuals.
- Runtime comparisons use identical hardware and workloads, including repeated runs.
- Results include a documented recommendation for default settings and limitations; tolerances are agreed before final evaluation.
- No production solver replacement is required to close the story.

**Dependencies:** 6.18 profile sensitivity; 6.27 surrogate benchmark. Complete the baseline before interpreting surrogate fidelity.

## 3. Story 6.31: Adaptive solar-terminator prediction cadence (P1)

**Research basis:** Taiwan skywave propagation experiment [R3].

**Hypothesis:** Increasing temporal sampling around path-local sunrise and sunset improves transition resolution at acceptable computational cost.

### Tasks
- Preserve native observation timestamps and UTC issue/valid times.
- Calculate solar zenith angle at path endpoints and candidate reflection regions; retain altitude assumptions.
- Compare a fixed 15-minute cadence with candidate 5-minute and 1-minute sampling near terminator crossings. These are experimental settings, not established optimal intervals.
- Define adaptive scheduling using solar geometry available at forecast issue time, avoiding future-observation leakage.
- Replay identical paths and frequencies across dawn, dusk and control periods.
- Measure transition timing error, missed transitions, prediction agreement, compute cost and data coverage.
- Add configurable cadence limits and a fallback to the baseline schedule.

### Acceptance criteria
- A replay compares fixed and adaptive schedules against the same independent observations where available.
- Transition errors are reported by frequency, path, season and solar geometry.
- Compute cost and missing-data rates accompany accuracy metrics.
- Missing PSK Reporter spots remain unknown unless credible-negative criteria are met.

**Dependencies:** 6.22 forecast-horizon benchmark; timestamp preservation; path geometry.

## 4. Story 6.32: Ray-bundle and landing-point dispersion (P2)

**Research basis:** IONORT wavefront astigmatism case study [R2].

**Hypothesis:** A bundle of neighboring launch configurations reveals spatial sensitivity hidden by a single best ray.

### Tasks
- Reuse the multimode ray-candidate representation proposed November 20.
- Sweep bounded elevation and azimuth perturbations around nominal launch configurations.
- Preserve individual candidate paths, hop count, mode, intercept and termination status.
- Compute landing-point dispersion in local tangent-plane coordinates; test antimeridian and polar handling.
- Compare bundle stability across grid resolutions and physical profile variants.
- Prototype a map overlay for candidate intercepts and descriptive dispersion contours.

### Acceptance criteria
- Multiple valid candidates remain available for inspection.
- Dispersion summaries are reproducible and retain sample counts and launch sampling assumptions.
- Visualization distinguishes modeled landing points from observed reception locations.
- Contours are not labeled probability or coverage guarantees without calibrated weights and independent validation.

**Dependencies:** 6.30 numerical benchmark; multimode candidate preservation. Wavefront curvature and coherent aperture require additional modeling and are outside the MVP.

## 5. SolaraSignal: compact RF representation benchmark (P2)

**Research basis:** Swarup and Hiremath [R4].

- Compare raw IQ and 64-, 32- and 16-dimensional embeddings on identical train/test splits.
- Preserve a representative raw IQ archive with SigMF metadata, capture settings, labels and provenance.
- Hold out capture sessions, transmitters and receiver configurations to prevent leakage.
- Measure macro-F1, per-class recall, SNR-stratified accuracy, calibration, encoded bytes including metadata, encoding latency and retrieval cost.
- Test whether embeddings preserve information needed for fingerprinting and channel characterization, not only modulation labels.
- Deliver a storage/accuracy trade-off report; do not delete raw IQ based on dimensionality reduction alone.

## 6. SolaraSignal: vector-quantized robustness spike (P3)

**Research basis:** Garuso and Kokalj-Filipovic [R5].

- Compare raw-IQ baseline, conventional filtering, learned denoising and vector-quantized classification.
- Separate synthetic adversarial perturbations from natural HF fading, interference, frequency drift and low SNR.
- Use identical datasets and splits; report clean accuracy, impaired accuracy, uncertainty, codebook utilization and inference cost.
- Evaluate against the previously proposed uncertainty-gated classifier.
- Advance only if improvements transfer to held-out real HF recordings without unacceptable clean-signal degradation.

## 7. Delivery order and decision gates

| Stage | Deliverable | Gate |
|---|---|---|
| A | 6.30 solver capability audit and frozen fixtures | Reproducible baseline |
| B | 6.30 numerical convergence report | Numerical error budget documented |
| C | 6.31 adaptive cadence replay | Accuracy/cost trade-off documented |
| D | 6.32 ray-bundle prototype | Stable descriptive dispersion, no unsupported probability claims |
| Parallel | SolaraSignal compact representation benchmark | Real-data retention and leakage controls |
| Later | Vector-quantized robustness spike | Real HF validation |

Keep the existing reachability/detectability separation (6.17), source provenance (6.20), independent MUF validation (6.25), and channel observations (6.26). Do not interpret a reduction in numerical error as proof of improved physical prediction or reception accuracy.

## 8. Research library manifest

Store annotated Markdown references and stable identifiers; include PDFs only when redistribution rights permit. Titles and identifiers below are carried forward from the brief and should be checked against publisher records before committing.

| ID | Reference and source | Suggested repository path | Priority |
|---|---|---|---|
| R1 | Li et al., Efficient and High-Accuracy Ray Tracing in Discretized Ionospheric Models. [Preprint](https://arxiv.org/abs/2506.18579), [DOI](https://doi.org/10.1109/TAP.2026.3681396) | `research/hf-propagation/2026-li-rtm-gd-ray-tracing.md` | Essential |
| R2 | Wavefront Astigmatism and Coherent-Aperture Limits in HF Skywave Propagation: An IONORT Case Study. [DOI](https://doi.org/10.15918/j.jbit1004-0579.2026.040) | `research/hf-propagation/2026-ionort-wavefront-astigmatism.md` | Supporting |
| R3 | The First Results of Ionospheric Skywave Propagation Experiment Over Taiwan. [DOI](https://doi.org/10.1029/2025RS008420) | `research/hf-propagation/2026-taiwan-skywave-experiment.md` | Essential |
| R4 | Swarup and Hiremath, Beyond Raw IQ: Compact Semantic Representations for Task-Oriented Automatic Modulation Classification. [Preprint](https://arxiv.org/abs/2611.28813) | `research/signal-classification/2026-compact-iq-representations.md` | SolaraSignal |
| R5 | Garuso and Kokalj-Filipovic, Vector Quantized Information Bottleneck Mitigation of Adversarial Attacks on Modulation Classifiers. [Preprint](https://arxiv.org/abs/2611.33456) | `research/signal-classification/2026-vector-quantized-amc.md` | SolaraSignal |

### Annotation requirements
For each reference record bibliographic metadata, publication status, source URL, access date, methodology, data availability, reported metrics, limitations, related story IDs and licensing. R1 motivates numerical convergence tests; R3 motivates temporal sampling; R2 motivates spatial sensitivity analysis but is a limited simulation case. R4's dimensional compression is not equivalent to measured storage savings, and R5's adversarial robustness does not establish natural HF robustness.

## 9. Open questions

- Which interpolation and solver controls are actually available in the current PyRayHF integration?
- Are independent oblique ionogram or beacon measurements accessible for matched validation?
- What numerical accuracy and compute budgets are appropriate for each product use case?
- Do proposed story numbers conflict with intervening backlog changes?

The next deliverable should be a reproducible numerical benchmark, not a new production predictor.
