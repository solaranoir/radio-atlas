# Radio Atlas / SolaraSphere Research Note
## December 4, 2026 | Proposed roadmap additions

Status: Proposed; story IDs retained from the December 4 brief. Priorities and implementation details are recommendations, not approved repository changes.

## Objective

Establish independent field-strength benchmarks, quantify model disagreement, and introduce observation-informed ionospheric state estimates without conflating physical reachability, channel behavior and reported reception. Coordinate with Ionosphere Sentinel through provider contracts rather than duplicating ingestion. This note does not assume that the current repository already implements these interfaces.

## 6.33 — External HF field-strength benchmark (P1)

Research: Zhu et al. [Exploring the Applicability of Three Popular Models for Predicting the Received Field Strength of HF Sky-Wave Propagation and Communication](https://doi.org/10.1029/2025SW004907). Previously covered in the reachability/detectability research; reuse the existing library entry.

Hypothesis: Independent measured field strength can reveal systematic errors that reception-only evaluation cannot identify.

Tasks:
- Audit access, licensing, measurement units, transmitter power, antenna configuration, frequency and temporal coverage of the study data.
- Define a versioned FieldStrengthObservation contract with timestamp, path endpoints, frequency, field strength in dBµV/m, uncertainty, measurement method and source.
- Benchmark REC533, ICEPAC and VOACAP where runnable implementations and comparable inputs exist; begin with one reproducible baseline.
- Match observations to model timescales; distinguish median predictions from instantaneous measurements.
- Record bias, MAE, RMSE, sample counts and residual quantiles by band, distance, local time and disturbance state.
- Keep receiver power, field strength, SNR and PSK Reporter reception distinct.

Acceptance: A reproducible benchmark manifest and report compare at least one baseline against independent measurements; missing metadata and unavailable datasets are explicitly reported. No conversion from PSK Reporter SNR to absolute field strength without calibration.

Dependencies: 6.17 detectability, 6.20 provenance, 6.25 independent validation.

## 6.34 — Multi-model ionospheric ensemble evaluation (P1)

Research: [Physics-Based Ensemble of Models for F2 Peak Parameters of the Ionosphere: Comparison With COSMIC-2 Measurements](https://doi.org/10.1029/2026SW005217), Space Weather, October 14, 2026. [Processed dataset](https://doi.org/10.5281/zenodo.20445848).

The study compares F2 peak density and height from four physics-based models and IRI20 against COSMIC-2 observations. Its archived ensemble dataset offers a bounded starting point.

Tasks:
- Inspect archived dataset, license, coordinate conventions and missingness.
- Define ModelStateSnapshot with valid time, issue time, model/version, grid, NmF2, hmF2, units and provenance.
- Compare individual members, unweighted ensemble and IRI baseline using matched observations.
- Evaluate bias, RMSE, spread-error relationship and interval coverage; do not assume ensemble spread is calibrated uncertainty.
- Hold out complete time blocks and storm events before fitting any ensemble weights.
- Investigate full electron-density profiles separately: peak parameters alone cannot reconstruct a unique ray-tracing medium.

Acceptance: Reproducible member-level and ensemble results; no future observations leak into model inputs; report where ensemble performance fails to improve on the baseline.

Dependencies: 6.18, 6.20, 6.28.

## 6.35 — D-region specification and absorption uncertainty (P1)

Research driver: [Improved Ionosphere D-region Specification for High Frequency Propagation](https://www.sbir.gov/topics/13111), Navy SBIR topic DON27BZ02-NV016, released November 4, 2026. This is a solicitation, not validated research results.

Tasks:
- Audit available D-region state and absorption products, including NOAA D-RAP; document frequency, cadence, coverage and model assumptions.
- Define a provider contract with valid time, altitude or path coverage, frequency, absorption estimate, uncertainty and provenance.
- Reuse 6.19 spatial association logic for D-region traversals; distinguish proxy indicators from calibrated path-integrated loss.
- Test quiet versus flare and particle-precipitation cases; compare no-absorption baseline with available absorption estimates.
- Prevent double-counting loss when a field-strength model already includes absorption.

Acceptance: Missing absorption remains unknown; path association and model assumptions are persisted; evaluation separates geometry from detectability and reports uncertainty. No production dependency on an unawarded solicitation.

Dependencies: 6.17, 6.19, 6.33.

## 6.36 — Lower-atmosphere disturbance attribution (P2)

Research: Chakraborty et al., [The Impacts of Tropospheric Gravity Wave-Generated MSTIDs on Skywaves at Mid-latitude North American Sector Observed and Modeled Using SuperDARN HF Radars](https://doi.org/10.1029/2025RS008464), Radio Science, September 2, 2026.

The study links modeled thunderstorm-driven gravity waves to medium-scale traveling ionospheric disturbances and changes in HF radar scatter geometry. Agreement is qualitative for the studied event, not proof that arbitrary thunderstorms predict amateur-radio openings.

Tasks:
- Define DisturbanceEvent with source, time interval, spatial footprint, event type, uncertainty and attribution status.
- Audit SuperDARN, GNSS TEC and historical meteorological data for a reproducible case study.
- Match events to ray corridors using spatial and temporal tolerances; test multiple lag windows.
- Compare event windows with matched quiet controls; account for solar/geomagnetic conditions and receiver activity.
- Test skip-distance changes and candidate ray geometry before reception outcomes.

Acceptance: An event replay distinguishes association from causation and documents confounders, controls and data gaps. No automatic thunderstorm-based propagation alerts.

Dependencies: 6.20, 6.21, 6.26, 6.31–6.32.

## 6.37 — Longitude-sector model evaluation (P2)

Research: Zhang, Sun and Lin, [F-Region Plasma Density Modulated by Zonal Wind in Lower Thermosphere Over Asian-Pacific Region](https://doi.org/10.1029/2026JA036126), JGR: Space Physics, November 25, 2026.

The study identifies regional wind-driven plasma transport as a contributor to longitudinal F-region density structure. It motivates regional evaluation rather than a universal correction.

Tasks:
- Define versioned geographic longitude sectors and preserve geomagnetic coordinates and local solar time.
- Stratify foF2, hmF2, NmF2 and propagation residuals by sector, season, latitude and local time.
- Compare East Asia, Central Pacific and American sectors where data coverage permits.
- Use matched cohorts and report sample counts and uncertainty; avoid mistaking uneven reporting coverage for physical structure.
- Hold out geographic sectors before evaluating any learned regional correction.

Acceptance: Sector-level metrics are reproducible and distinguish coverage gaps from model errors. No new wind-model dependency until the diagnostic demonstrates value.

Dependencies: 6.20, 6.21, 6.34.

## 6.38 — Observation-informed nowcast architecture (P2)

Research: Dandenault et al., [The High-Latitude Workbox for the Ionosphere (HAWK-I): A New Toolkit for Real-Time Specification of the Arctic Ionosphere](https://doi.org/10.1029/2026SW005159), Space Weather, September 2026.

HAWK-I demonstrates a multi-model assimilation architecture using GNSS and radio-occultation observations at five-minute cadence. Its Arctic validation is not evidence of equivalent global HF performance.

Tasks:
- Write an ADR defining ownership across Radio Atlas, SolaraSphere and Ionosphere Sentinel.
- Define IonosphericStateProvider with background state, observation-informed state, issue/valid time, coverage, uncertainty, source version and quality flags.
- Audit accessible observations and latency; begin with historical replay rather than live assimilation.
- Compare background-only, observation-informed and stale-data fallback paths using identical ray-tracing configurations.
- Record observation age, processing latency, model disagreement and provenance; prevent future-data leakage in replay.
- Test unavailable providers, partial coverage, late data, duplicate events and deterministic replay.
- Establish a cadence based on measured data availability and compute cost, not an assumed five-minute requirement.

Acceptance: A versioned provider interface and replay demonstrate how observation-informed state changes physical and HF prediction metrics. Baseline remains available during provider failure. Do not claim improved HF performance until independent evaluation supports it.

Dependencies: 6.20, 6.28, 6.34, Sentinel integration contract.

## Implementation sequence and gates

1. Data feasibility: verify access, licenses, coverage and units for 6.33–6.35; establish benchmark manifests.
2. Baselines: implement field-strength and ensemble evaluation; preserve existing PyRayHF baseline and separate reception metrics.
3. Diagnostics: introduce absorption uncertainty, disturbance events and longitude-sector stratification.
4. Nowcast replay: integrate Sentinel context through an adapter; compare background and observation-informed states.
5. Deployment decision: only promote components that demonstrate reproducible improvement, acceptable runtime, data availability and operational fallback.

Cross-cutting tests: schema/unit validation, timestamp alignment, geographic matching, missing-data semantics, source deduplication, reproducible replay, chronological and geographic holdouts, and failure injection. Missing reception reports are not confirmed negatives. Report coverage and unknown rates alongside accuracy.

## Research library additions

| Folder | Reference | Priority / action |
|---|---|---|
| research/hf-propagation/ | [Zhu et al., HF sky-wave field-strength model comparison](https://doi.org/10.1029/2025SW004907) | Core; update existing annotation, avoid duplicate |
| research/ionosphere-modeling/ | [Physics-Based Ensemble of Models for F2 Peak Parameters of the Ionosphere: Comparison With COSMIC-2 Measurements](https://doi.org/10.1029/2026SW005217) | Core; add |
| research/hf-propagation/ | [Chakraborty et al., The Impacts of Tropospheric Gravity Wave-Generated MSTIDs on Skywaves at Mid-latitude North American Sector Observed and Modeled Using SuperDARN HF Radars](https://doi.org/10.1029/2025RS008464) | Core; add |
| research/ionosphere-modeling/ | [Zhang et al., F-Region Plasma Density Modulated by Zonal Wind in Lower Thermosphere Over Asian-Pacific Region](https://doi.org/10.1029/2026JA036126) | Supporting; add |
| research/ionosphere-modeling/ | [Dandenault et al., The High-Latitude Workbox for the Ionosphere (HAWK-I): A New Toolkit for Real-Time Specification of the Arctic Ionosphere](https://doi.org/10.1029/2026SW005159) | Core architecture; add |
| research/datasets-tools/ | [Processed F2 ensemble dataset](https://doi.org/10.5281/zenodo.20445848) | Dataset reference; audit license |
| research/reports/ | [Navy D-region SBIR solicitation](https://www.sbir.gov/topics/13111) | Research requirements only; not a paper |

Store annotations with DOI, publication date, source URL, methodology, limitations, data availability, related story IDs and license. Do not commit publisher PDFs without checking redistribution rights. No new signal-classification paper was identified in the recovered December 4 shortlist; no artificial addition is made to that track.

## Open decisions and limitations

Story IDs are proposed and should be checked against the current issue registry. Repository code and actual provider interfaces were not inspected for this note. Source links for the ensemble, MSTID, longitude-sector, HAWK-I and solicitation were checked against search results; the Zhu DOI is carried forward from the earlier brief. Access to underlying measurements and operational model outputs remains unconfirmed. This is a research-to-roadmap proposal, not evidence that the experiments have been implemented or validated.
