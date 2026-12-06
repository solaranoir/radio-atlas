"""The baseline statistical forecaster (Phase 4 Story 5.2).

For each forecast hour, the same hour of day on the previous
``lookback_days`` days (diurnal pattern), weighted so recent days count
more (``half_life_days``: conditions drift with the season, and four weeks
of history can't show a yearly cycle):

- Opening probability: the weighted share of those hours that were open,
  shrunk towards 50% by ``prior_strength`` so a short history never gives
  0% or 100%.
- Activity: the weighted median of their reports, with the 10th and 90th
  percentiles as an 80% range.
- Solar adjustment: when the latest Kp shows a geomagnetic disturbance
  (``disturbed_kp`` or more), past hours under the same conditions count
  ``kp_match_weight`` times as much, for forecast hours within
  ``kp_match_lead_hours`` (disturbances rarely last longer). The effect
  comes from the history itself; nothing assumes how a storm acts on a
  band. Without disturbed hours in the history there's nothing to adjust
  from, and the forecast says so.

Hours that weren't collected (outages) are skipped, not counted as closed.
Every parameter is part of the version, as for anomaly baselines.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

from app.forecast.base import ForecastModel
from app.forecast.inputs import ForecastInputs
from app.forecast.models import (
    GRANULARITY,
    ActivityInterval,
    ConfidenceLevel,
    Forecast,
    ForecastConfidence,
    ForecastHour,
    ForecastRequest,
)
from app.forecast.outcomes import OPENING_DEFINITION, is_open

DAY = timedelta(days=1)
# Kp is published every three hours.
KP_MAX_AGE = timedelta(hours=3)


@dataclass(frozen=True)
class BaselineConfig:
    label: str = "seasonal-baseline-v1"
    lookback_days: int = 28
    half_life_days: float = 7.0
    prior_strength: float = 1.0
    interval_coverage: float = 0.8
    disturbed_kp: float = 5.0
    kp_match_weight: float = 4.0
    kp_match_lead_hours: int = 12
    # Fewer comparable hours than this: no activity range, low confidence.
    min_samples: int = 3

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


def effective_samples(weights: Sequence[float]) -> float:
    """Kish's effective sample size: how many equal-weight samples these are worth."""

    squares = sum(weight * weight for weight in weights)
    return sum(weights) ** 2 / squares if squares else 0.0


class SeasonalBaselineModel(ForecastModel):
    name = "seasonal_baseline"

    def __init__(self, config: BaselineConfig = BaselineConfig()) -> None:
        self.config = config
        self.version = config.version
        self.history = config.lookback_days * DAY + 2 * DAY

    async def forecast(self, request: ForecastRequest, inputs: ForecastInputs) -> Forecast:
        config = self.config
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

        hours: list[ForecastHour] = []
        matched_any = False
        for hour in request.hours():
            adjust = disturbed_now and hour - inputs.data_through < timedelta(
                hours=config.kp_match_lead_hours
            )
            samples, matched = self._samples(request, inputs, hour, adjust)
            matched_any |= matched
            hours.append(self._hour(hour, samples, adjust and not matched))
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
            hours=tuple(hours),
            expires_at=request.start + GRANULARITY,
            method_notes=tuple(notes),
        )

    def _samples(
        self, request: ForecastRequest, inputs: ForecastInputs, hour: datetime, adjust: bool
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
                    open=is_open(request.target, activity),
                    weight=weight,
                )
            )
        return samples, matched

    def _hour(self, hour: datetime, samples: list[Sample], unmatched: bool) -> ForecastHour:
        config = self.config
        weights = [sample.weight for sample in samples]
        total = sum(weights)
        opened = sum(sample.weight for sample in samples if sample.open)
        probability = (opened + 0.5 * config.prior_strength) / (total + config.prior_strength)
        n_eff = effective_samples(weights)
        coverage = len(samples) / config.lookback_days
        reasons: list[str] = []
        if unmatched:
            reasons.append("Kp is disturbed, but no past hour like this one was.")
        if len(samples) < config.min_samples:
            reasons.append(
                f"Only {len(samples)} comparable past hour(s); at least "
                f"{config.min_samples} are needed for an activity range."
            )
            return ForecastHour(
                start=hour,
                opening_probability=probability,
                activity=None,
                confidence=ForecastConfidence(
                    level="low",
                    score=0.0,
                    history_hours=len(samples),
                    coverage=coverage,
                    reasons=tuple(reasons),
                ),
            )
        reports = [float(sample.reports) for sample in samples]
        tail = (1 - config.interval_coverage) / 2
        level: ConfidenceLevel = "high" if n_eff >= 10 else "medium" if n_eff >= 5 else "low"
        if level != "high":
            reasons.append(f"History is worth about {n_eff:.0f} days of this hour.")
        if coverage < 0.75:
            reasons.append(f"Data for {coverage:.0%} of the last {config.lookback_days} days.")
            level = "low" if level == "medium" else "medium" if level == "high" else level
        return ForecastHour(
            start=hour,
            opening_probability=probability,
            activity=ActivityInterval(
                expected=weighted_quantile(reports, weights, 0.5),
                lower=weighted_quantile(reports, weights, tail),
                upper=weighted_quantile(reports, weights, 1 - tail),
                coverage=config.interval_coverage,
            ),
            confidence=ForecastConfidence(
                level=level,
                score=min(1.0, n_eff / 20) * coverage,
                history_hours=len(samples),
                coverage=coverage,
                reasons=tuple(reasons),
            ),
        )
