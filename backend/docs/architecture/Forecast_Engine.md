# Forecast Engine

Phase 4 Epic 5. Band-opening forecasts: for a band and mode, or a station,
the chance of an opening in each of the next hours, with the activity
expected and how far to trust it. This page is the contract every forecast
model implements (Story 5.1). The baseline statistical model (5.2),
confidence scoring (5.3) and backtests (5.4) build on it.

Forecasts run on our own code from the Phase 3 rollups. No AI model is
called and nothing is paid for (ADR-011).

Code: `app/forecast/`.

## Decision record

ADR-005 asks for interchangeable forecast models behind one interface, with
the API and UI independent of the method. This contract implements it, with
these choices:

| Decision | Choice | Why |
| --- | --- | --- |
| Granularity | UTC clock hours | The rollups' grain (`analytics_band_hourly`, `analytics_station_hourly`); finer forecasts would claim precision the data doesn't have |
| Horizon | 1 to 48 hours, starting with the next whole hour | Operators plan sessions hours to a day or two ahead. Beyond that, solar activity can't be anticipated from this data |
| Targets | A band and mode, or a station sending or receiving | What the rollups record. Rollups carry no geography, so ADR-005's `predicted_regions` waits for a model with path data |
| What "open" means | A versioned definition, `opening-v1` (below) | Probabilities must be checkable against what happened, the same way for every model |
| Inputs | Passed in by the service; models never query the database | A model can't see data from after `as_of`, so backtests replay any past moment honestly |
| Interface | Async `forecast(request, inputs)` | ADR-005's provider interface; async so a future model can call a service (VOACAP, an ML endpoint) |
| Storage | None yet | Forecasts are computed on demand from rollups. Storing them for calibration is Epic 7's decision, sized against the 30 GB database |

## The request

```python
ForecastRequest(
    target=BandTarget(band="10m", mode="FT8"),  # or StationTarget(callsign, direction)
    as_of=datetime(2026, 12, 6, 10, 20, tzinfo=UTC),  # when the forecast is made
    horizon_hours=6,  # 1 to 48
)
```

The forecast covers whole hours from the next hour at or after `as_of`:
11:00 to 17:00 here. `as_of` defaults to now. A past `as_of` gives the
forecast as it would have been made then, which is how backtests work.

## What a model is given

`ForecastInputs` holds the target's hourly rollups and the Kp and solar
flux readings in `[history_start, data_through)`:

- `data_through` is the end of the newest complete rollup hour at `as_of`.
  Hourly rollups are built at 15 minutes past each hour for the hour
  before, so at 10:20 data runs through 10:00, and at 10:10 through 09:00.
- `history_start` is `data_through` minus the model's declared `history`.
- An hour with no rollup row for the target had no reports, provided the
  hour was collected. `collected` is the set of hours in which any band had
  a rollup: 20m FT8 is never silent while ingestion runs, so an hour with
  no rollups at all was an outage (such as 2026-11-30 to 12-03), not a
  quiet hour. Hours not collected are unknown, and models skip them rather
  than count them as closed.

## The forecast

```text
Forecast
├── target, issued_at (= as_of), data_through
├── model: name and version, e.g. persistence / persistence-v1
├── opening_definition: opening-v1
├── expires_at: when the next rollup could change it
├── method_notes: what the model did, in plain sentences
└── hours: one per forecast hour, consecutive
    ├── start
    ├── opening_probability: P(open), 0 to 1
    ├── activity: expected reports, lower and upper bounds, and the bounds' coverage (0.8 is an 80% range)
    └── confidence: level (high, medium, low), score, history_hours, coverage, reasons, drivers
```

**Uncertainty** is stated in two ways. The opening probability is the
uncertainty about the yes/no question. The activity range is the
uncertainty about how busy the band will be. Its `coverage` says what
share of outcomes the range is meant to contain, so it can be checked.

**Confidence** says how far to trust the hour's forecast, separately from
what it predicts. A 50% opening probability can be well founded, from a
long and consistent history, or a shrug, from no history. `level` is what
the UI shows, as with evidence (ADR-004). `score` orders forecasts within
a level. `drivers` are what set the score, and `reasons` are the details
of those that lowered it, so the UI can say why. An hour with no activity
range always has low confidence. [Confidence scoring](#confidence-scoring)
has the rules.

Every forecast names its model version and opening definition, so stored
or compared forecasts can always be traced to what made them.

## What "open" means

`app/forecast/outcomes.py`, version `opening-v1`:

| Target | Open in an hour when |
| --- | --- |
| Band and mode | At least 10 reports from at least 3 senders |
| Station | At least 1 report (heard, for a sender; hearing others, for a receiver) |

Three senders keep a single busy station or beacon from counting as an
opening. On 20m FT8 nearly every hour qualifies. The definition earns its
keep on 10m to 17m, which open and close with the Sun. Changing a threshold
is a new version: forecasts and scores always name the version they used.

## The model interface

```python
class ForecastModel(ABC):
    name: str  # in settings and forecasts: "persistence"
    version: str  # changes when output for the same inputs could change
    history: timedelta  # history needed before as_of
    max_horizon_hours: int  # at most 48

    def supports(self, target) -> bool: ...
    async def forecast(self, request, inputs) -> Forecast: ...
```

`ForecastService` (`app/forecast/service.py`) does everything a model
shouldn't:
1. Picks the model, by name or the default.
2. Checks it supports the target and horizon.
3. Loads its history up to `data_through`.
4. Runs it, then checks the answer:
   - the right target;
   - exactly the requested hours;
   - `issued_at` equal to `as_of`;
   - no data from after `data_through`;
   - the model's own name and version.

A forecast that fails is refused (`ForecastContractError`) and logged, and
never shown. A request no model can answer raises
`ForecastUnavailableError` with a reason: `unknown_model`,
`unsupported_target`, `horizon_too_long`, or `no_history`.

`no_history` is the data-sufficiency check. A target with no reports at
all in the model's history window can't be forecast: a band that isn't
ingested (only 20m, 17m, 15m, 12m and 10m are), or a station that hasn't
been heard. Without the check, both would be forecast as confidently
closed.

## Models

| Model | Version | Story | Purpose |
| --- | --- | --- | --- |
| `persistence` | `persistence-v1` | 5.1 | Reference only: each hour repeats the same hour on the latest day already seen. Probabilities are 0 or 1, and confidence is always low |
| `seasonal_baseline` | `seasonal-baseline-v2.<fingerprint>` | 5.2, 5.3 | The default: the same hour over recent weeks, adjusted for geomagnetic disturbance (below) |

Persistence is the standard yardstick for forecasts. Radio activity follows
the day, so "same as yesterday" is a fair guess with no idea of its own
uncertainty. Backtests (5.4) report each model's skill against it; a model
that doesn't beat persistence isn't worth showing.

`RADIO_ATLAS_FORECAST_MODEL` picks the default model (`seasonal_baseline`,
or `persistence`). Requests can name either. Nothing calls the service yet:
the forecast API is Epic 6.

### The baseline statistical model

Story 5.2, `app/forecast/baseline.py`. For each forecast hour:

1. **Diurnal pattern.** It takes the same hour of day on each of the last
   28 days. Bands open and close with the Sun, so the same hour on other
   days is the best guide to this one.
2. **Seasonal drift.** Recent days count more: a day's weight halves every
   7 days. Openings shift with the season, and recency follows the shift.
   Rollups go back only to early November 2026, so a yearly cycle can't be
   learned yet. Weekday effects (contest weekends) are left out too, with
   only four samples of each weekday.
3. **Opening probability.** The weighted share of those hours that were
   open, shrunk towards 50% as if one more hour had been half open. A
   short history never gives 0% or 100%.
4. **Activity.** The weighted median of their reports, with a range of
   stated coverage ([below](#confidence-scoring)). Hours without reports
   count as 0.
5. **Solar adjustment.** If the latest Kp (at most 3 hours old) is 5 or
   more, a geomagnetic storm, then for the next 12 hours, past hours that
   were also disturbed count 4 times as much. Storms rarely last longer
   than that.
   - The effect comes from what those hours showed; nothing assumes how a
     storm acts on a band.
   - If no past hour was disturbed, there's nothing to learn from. The
     forecast says so in its notes and its hours' reasons, and assumes
     quiet conditions.

Hours that weren't collected are skipped. With fewer than 3 comparable
hours, an hour gets a probability but no activity range, and low confidence.

**Versioning.** Every parameter is in `BaselineConfig`. The version is a
label plus a fingerprint of all of them, as for anomaly baselines, so a
tuned model is never mistaken for the original. The label went from `v1`
to `v2` when Story 5.3 changed the ranges and confidence.

| Parameter | Default |
| --- | --- |
| `lookback_days` | 28 |
| `half_life_days` | 7 |
| `prior_strength` | 1 (one half-open hour) |
| `interval_coverage` | 0.8 |
| `disturbed_kp` | 5 (G1 storm) |
| `kp_match_weight` | 4 |
| `kp_match_lead_hours` | 12 |
| `min_samples` | 3 |
| `history_half` | 5 (days of history that score 0.5) |

These are first choices, not tuned values. Backtests (5.4) measure them
against persistence before any is changed.

## Confidence scoring

Story 5.3, `app/forecast/confidence.py`. Two separate questions: how wide
the activity range is, and how far to trust the hour.

### Ranges that mean what they say

The range is built from order statistics of the comparable past hours.
Of `n` past values, the range from the `j`-th smallest to the `j`-th
largest contains the next value with probability `(n + 1 - 2j) / (n + 1)`,
whatever the distribution, as long as those hours are alike. The model uses
the narrowest such range that reaches 80%, and states its exact coverage.

| Days of history | Range | Stated coverage |
| --- | --- | --- |
| 28 | 2nd smallest to 2nd largest | 86% |
| 19 | 2nd smallest to 2nd largest | 80% |
| 9 to 18 | Smallest to largest | 80% to 90% |
| 5 | Smallest to largest | 67% |
| 3 | Smallest to largest | 50% |

With fewer than 9 days, even the full range can't promise 80%. It then
states the coverage it has rather than claim more than its data supports.
A test simulates 4,000 forecasts at each history length and checks that
outcomes fall inside the range as often as it claims.

"Alike" is an assumption. Recency weighting exists because conditions
drift, and a drifting season makes the newest outcome likelier to fall
outside. Story 5.4's backtests measure the coverage achieved on real
history, which is the check that matters.

### How far to trust the hour

The score is the product of three drivers, each from 0 to 1. Each is kept
with the forecast, so the UI can show what limited it:

| Driver | Factor | Lowered when |
| --- | --- | --- |
| `history` | `n_eff / (n_eff + 5)` | Few comparable days. `n_eff` is the effective number of days (Kish's effective sample size of the recency weights): about 18 for a full 28 days, 9 for the last 10, 5 for the last 5 |
| `freshness` | 0.75 after 2 hours without data, 0.45 after 12 | Ingestion has stopped, so current conditions are unknown |
| `solar_match` | 0.6 | The field is disturbed now and no past hour like this one was |

| Level | Score |
| --- | --- |
| high | 0.65 or more |
| medium | 0.4 or more |
| low | Below 0.4, or no activity range |

A full 28 days scores about 0.78 (high), 10 days about 0.65, 5 days about
0.5 (medium), and 2 days about 0.29 (low). Confidence falls gradually as
history thins, not at a cliff. `reasons` lists the drivers that lowered
the score, largest effect first, for example "No data for the last 14
hours, so current conditions are unknown."

The opening probability carries its own uncertainty through its shrinkage
towards 50%. Whether a stated 70% opens 70% of the time is calibration,
measured by the backtests (5.4) and the evaluation harness (Epic 7).

## Tests

`tests/unit/forecast/test_forecast_contract.py` covers:
- **Requests:** forecast hours, horizon limits, timezones, targets.
- **Hours and intervals:** ordering, finite values, coverage, the
  no-interval rule.
- **Forecast shape:** consecutive hours, no future data, no past hours, a
  JSON round trip.
- **Checks:** `check_forecast` reporting every mismatch.
- **Opening and inputs:** the opening definition and what inputs know.

`test_persistence_and_service.py` covers:
- **Persistence:** the model itself, including hours looked up two days
  back and hours before collection began.
- **History:** `data_through` and the history requested, including a past
  `as_of`.
- **Refusals:** the service refusing broken forecasts and requests a model
  can't answer.

`test_confidence.py` covers confidence scoring:
- **Ranges:** order-statistic ranges and their stated coverage at each
  history length, with simulated forecasts checking that coverage holds.
- **Drivers:** history scores falling gradually, freshness after outages,
  the solar match, the score as a product, and reasons led by the largest
  effect.
- **Levels:** the level thresholds.

`test_persistence_and_service.py` also checks that a target never heard is
refused (`no_history`).

`test_baseline.py` covers the baseline model:
- **Patterns:** the diurnal pattern, recency weighting (against the exact
  expected value) and the spread of the range.
- **Missing data:** outage hours skipped rather than counted as closed, and
  too little history.
- **Solar adjustment:** a disturbed field favouring past disturbed hours
  for 12 hours only, and no disturbed history (noted, not adjusted).
- **Bookkeeping:** versions that follow the parameters, the weighted
  statistics, and the default-model setting.

`tests/integration/forecast/test_forecast_history.py` loads inputs from
Postgres: only the target's band, mode or station, only the window, nothing
from after `data_through`, and the collected hours.
