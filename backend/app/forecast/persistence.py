"""The persistence reference model (Story 5.1): this hour will be like yesterday's.

The standard reference for scoring forecasts. Radio activity follows the
day, so "the same hour yesterday" is hard to beat on a single day and has
no idea of uncertainty. Backtests (Story 5.4) report every model's skill
against it: a model that doesn't beat persistence isn't worth showing.
It also shows that the interface admits more than one method. It is not
meant for visitors: its confidence is always low.
"""

from __future__ import annotations

from datetime import timedelta

from app.forecast.base import ForecastModel
from app.forecast.inputs import ForecastInputs
from app.forecast.models import (
    GRANULARITY,
    Forecast,
    ForecastConfidence,
    ForecastHour,
    ForecastRequest,
)
from app.forecast.outcomes import OPENING_DEFINITION, is_open

DAY = timedelta(days=1)


class PersistenceModel(ForecastModel):
    name = "persistence"
    version = "persistence-v2"
    # Forecasts up to 48 hours ahead look back to the same hour 1 or 2 days
    # before, whichever is the latest one already seen. (The service adds the
    # days the opening threshold needs.)
    history = timedelta(days=3)

    async def forecast(self, request: ForecastRequest, inputs: ForecastInputs) -> Forecast:
        threshold = inputs.opening_threshold()
        hours = []
        for hour in request.hours():
            past = hour - DAY
            while past >= inputs.data_through:
                past -= DAY
            if inputs.known(past):
                activity = inputs.at(past)
                hours.append(
                    ForecastHour(
                        start=hour,
                        opening_probability=1.0
                        if is_open(request.target, activity, threshold)
                        else 0.0,
                        # One past value is not a range: claiming coverage would be false.
                        activity=None,
                        confidence=ForecastConfidence(
                            level="low",
                            score=0.2,
                            history_hours=1,
                            coverage=1.0,
                            reasons=("Repeats one past hour; no measure of uncertainty.",),
                        ),
                    )
                )
            else:
                hours.append(
                    ForecastHour(
                        start=hour,
                        opening_probability=0.5,
                        activity=None,
                        confidence=ForecastConfidence(
                            level="low",
                            score=0.0,
                            history_hours=0,
                            coverage=0.0,
                            reasons=("No data for the same hour on a previous day.",),
                        ),
                    )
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
            method_notes=("Each hour repeats the same hour on the latest day already seen.",),
        )
