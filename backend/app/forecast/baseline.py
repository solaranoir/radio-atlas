"""The baseline statistical forecaster (Phase 4 Story 5.2).

For each forecast hour, the same hour of day on the previous
``lookback_days`` days (diurnal pattern), weighted so recent days count
more (``half_life_days``: conditions drift with the season, and four weeks
of history can't show a yearly cycle):

- Opening probability: the weighted share of those hours that were open,
  shrunk towards 50% by ``prior_strength`` so a short history never gives
  0% or 100%.
- Activity: the weighted median of their reports, with an order-statistic
  range of the stated coverage (confidence.py).
- Solar adjustment: when the latest Kp shows a geomagnetic disturbance
  (``disturbed_kp`` or more), past hours under the same conditions count
  ``kp_match_weight`` times as much, for forecast hours within
  ``kp_match_lead_hours`` (disturbances rarely last longer). The effect
  comes from the history itself; nothing assumes how a storm acts on a
  band. Without disturbed hours in the history there's nothing to adjust
  from, and the forecast says so.

Hours that weren't collected (outages) are skipped, not counted as closed.
Confidence is scored from its drivers in confidence.py (Story 5.3).
Every parameter is part of the version, as for anomaly baselines.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

from app.forecast.base import ForecastModel
from app.forecast.confidence import (
    HISTORY_HALF,
    freshness_driver,
    history_driver,
    order_statistic_interval,
    score_confidence,
    solar_match_driver,
)
from app.forecast.inputs import ForecastInputs
from app.forecast.models import (
    GRANULARITY,
    ActivityInterval,
    ConfidenceDriver,
    Forecast,
    ForecastHour,
    ForecastRequest,
)
from app.forecast.outcomes import OPENING_DEFINITION, is_open

DAY = timedelta(days=1)
# Kp is published every three hours.
KP_MAX_AGE = timedelta(hours=3)


@dataclass(frozen=True)
class BaselineConfig:
    label: str = "seasonal-baseline-v3"
    lookback_days: int = 28
    half_life_days: float = 7.0
    prior_strength: float = 1.0
    interval_coverage: float = 0.8
    disturbed_kp: float = 5.0
    kp_match_weight: float = 4.0
    kp_match_lead_hours: int = 12
    # Fewer comparable hours than this: no activity range, low confidence.
    min_samples: int = 3
    # Confidence (confidence.py): part of the version, since they change output.
    history_half: float = HISTORY_HALF

    def fingerprint(self) -> str:
        payload = json.dumps(asdict(self), sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()[:10]

    @property
    def version(self) -> str:
        return f"{self.label}.{self.fingerprint()}"


@dataclass(frozen=True)
class Sample:
    """A comparable past hour and how much it counts."""

    start: datetime
    reports: int
    open: bool
    weight: float


def weighted_quantile(values: Sequence[float], weights: Sequence[float], q: float) -> float:
    """The ``q`` quantile of ``values`` under ``weights`` (lower value on ties)."""

    pairs = sorted(zip(values, weights, strict=True))
    total = sum(weight for _, weight in pairs)
    running = 0.0
    for value, weight in pairs:
        running += weight
        if running >= q * total - 1e-12:
            return value
    return pairs[-1][0]


class SeasonalBaselineModel(ForecastModel):
    name = "seasonal_baseline"

    def __init__(self, config: BaselineConfig = BaselineConfig()) -> None:
        self.config = config
        self.version = config.version
        self.history = config.lookback_days * DAY + 2 * DAY

    async def forecast(self, request: ForecastRequest, inputs: ForecastInputs) -> Forecast:
        config = self.config
        threshold = inputs.opening_threshold()
        kp_now = inputs.latest_solar("kp_index", inputs.data_through, KP_MAX_AGE)
        disturbed_now = kp_now is not None and kp_now.value >= config.disturbed_kp
        notes = [
            f"Based on the same hour on each of the last {config.lookback_days} days, "
            f"recent days counting more.",
        ]
        if kp_now is None:
            notes.append("No recent Kp reading, so no solar adjustment.")
        elif disturbed_now:
            notes.append(
                f"Kp is {kp_now.value:g}: for the next {config.kp_match_lead_hours} hours, past "
                f"hours with Kp {config.disturbed_kp:g} or more count "
                f"{config.kp_match_weight:g} times as much."
            )

        fresh = freshness_driver(inputs)
        hours: list[ForecastHour] = []
        matched_any = False
        for hour in request.hours():
            adjust = disturbed_now and hour - inputs.data_through < timedelta(
                hours=config.kp_match_lead_hours
            )
            samples, matched = self._samples(request, inputs, hour, adjust, threshold)
            matched_any |= matched
            hours.append(self._hour(hour, samples, fresh=fresh, disturbed=adjust, matched=matched))
        if disturbed_now and not matched_any:
            notes.append(
                "The history has no disturbed hours to learn from, so the forecast "
                "assumes quiet conditions."
            )
        return Forecast(
            target=request.target,
            issued_at=request.as_of,
            data_through=inputs.data_through,
            model=self.info,
            opening_definition=OPENING_DEFINITION,
            opening_threshold=threshold,
            hours=tuple(hours),
            expires_at=request.start + GRANULARITY,
            method_notes=tuple(notes),
        )

    def _samples(
        self,
        request: ForecastRequest,
        inputs: ForecastInputs,
        hour: datetime,
        adjust: bool,
        threshold: float | None,
    ) -> tuple[list[Sample], bool]:
        config = self.config
        samples: list[Sample] = []
        matched = False
        for days in range(1, config.lookback_days + 1):
            past = hour - days * DAY
            if past >= inputs.data_through or not inputs.known(past):
                continue
            activity = inputs.at(past)
            weight = 0.5 ** (days / config.half_life_days)
            if adjust:
                kp = inputs.latest_solar("kp_index", past, KP_MAX_AGE)
                if kp is not None and kp.value >= config.disturbed_kp:
                    weight *= config.kp_match_weight
                    matched = True
            samples.append(
                Sample(
                    start=past,
                    reports=activity.reports if activity else 0,
                    open=is_open(request.target, activity, threshold),
                    weight=weight,
                )
            )
        return samples, matched

    def _hour(
        self,
        hour: datetime,
        samples: list[Sample],
        *,
        fresh: ConfidenceDriver,
        disturbed: bool,
        matched: bool,
    ) -> ForecastHour:
        config = self.config
        weights = [sample.weight for sample in samples]
        total = sum(weights)
        opened = sum(sample.weight for sample in samples if sample.open)
        probability = (opened + 0.5 * config.prior_strength) / (total + config.prior_strength)
        drivers = (
            history_driver(weights, config.lookback_days, config.history_half),
            fresh,
            solar_match_driver(disturbed, matched),
        )
        coverage = len(samples) / config.lookback_days
        if len(samples) < config.min_samples:
            confidence = score_confidence(
                drivers, history_hours=len(samples), coverage=coverage, quantified=False
            )
            return ForecastHour(
                start=hour,
                opening_probability=probability,
                activity=None,
                confidence=confidence.model_copy(
                    update={
                        "reasons": (
                            f"Only {len(samples)} comparable past hour(s); at least "
                            f"{config.min_samples} are needed for an activity range.",
                            *confidence.reasons,
                        )
                    }
                ),
            )
        reports = [float(sample.reports) for sample in samples]
        expected = weighted_quantile(reports, weights, 0.5)
        lower, upper, interval_coverage = order_statistic_interval(
            reports, config.interval_coverage
        )
        return ForecastHour(
            start=hour,
            opening_probability=probability,
            activity=ActivityInterval(
                expected=expected,
                # Widening to include the recency-weighted median only adds coverage.
                lower=min(lower, expected),
                upper=max(upper, expected),
                coverage=interval_coverage,
            ),
            confidence=score_confidence(drivers, history_hours=len(samples), coverage=coverage),
        )
