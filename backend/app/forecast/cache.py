"""Serving forecasts without recomputing them (Phase 4 Story 6.1).

A forecast can't change until the next hourly rollup, so the first request
for a target, model and horizon after a rollup computes it and later ones
are served from memory until it expires. Refusals (``no_history``) are kept
as well. Concurrent requests for the same forecast share one computation.
Forecasts cost no money, but each reads 29 days of rollups from a database
with a tenth of a CPU, which is what this saves.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from app.forecast.base import ForecastUnavailableError
from app.forecast.models import BandTarget, Forecast, StationTarget
from app.forecast.service import ROLLUP_DELAY, ForecastService, data_through

Key = tuple[str, int, str, datetime]
Entry = Forecast | ForecastUnavailableError


class ForecastCache:
    def __init__(
        self,
        service: ForecastService,
        *,
        max_entries: int = 512,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.service = service
        self._max = max_entries
        self._now = now
        self._entries: OrderedDict[Key, Entry] = OrderedDict()
        self._inflight: dict[Key, asyncio.Task[Entry]] = {}

    def now(self) -> datetime:
        return self._now()

    def fresh_until(self) -> datetime:
        """When the next rollup lands and today's forecasts are replaced."""

        return data_through(self._now()) + timedelta(hours=1) + ROLLUP_DELAY

    def __len__(self) -> int:
        return len(self._entries)

    async def forecast(
        self,
        target: BandTarget | StationTarget,
        *,
        horizon_hours: int,
        model: str | None = None,
    ) -> Forecast:
        """The current forecast, computed at most once per rollup hour."""

        now = self._now()
        key: Key = (
            target.model_dump_json(),
            horizon_hours,
            model or self.service.default,
            data_through(now),
        )
        entry = self._entries.get(key)
        if entry is None:
            task = self._inflight.get(key)
            if task is None:
                task = asyncio.ensure_future(self._compute(target, horizon_hours, model, now))
                self._inflight[key] = task
                task.add_done_callback(lambda _: self._inflight.pop(key, None))
            entry = await asyncio.shield(task)
            self._store(key, entry)
        else:
            self._entries.move_to_end(key)
        if isinstance(entry, ForecastUnavailableError):
            raise entry
        return entry

    async def _compute(
        self,
        target: BandTarget | StationTarget,
        horizon_hours: int,
        model: str | None,
        now: datetime,
    ) -> Entry:
        try:
            return await self.service.forecast(
                target, horizon_hours=horizon_hours, as_of=now, model=model
            )
        except ForecastUnavailableError as error:
            return error

    def _store(self, key: Key, entry: Entry) -> None:
        # Entries from earlier rollup hours are stale: drop them first.
        current = key[3]
        for stale in [k for k in self._entries if k[3] != current]:
            del self._entries[stale]
        self._entries[key] = entry
        self._entries.move_to_end(key)
        while len(self._entries) > self._max:
            self._entries.popitem(last=False)
