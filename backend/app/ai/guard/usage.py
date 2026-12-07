"""AI usage per feature and per endpoint, and alerts on spikes (Phase 4 Story 10.2).

Daily counts go in ``ai_usage_days``: one row per UTC day for each feature
(the request ``purpose``, e.g. ``qso_story``) and each AI endpoint (e.g.
``POST /qso-stories``). The spend itself stays in ``ai_spend_days``, which
the budget uses.

Alerts are log records with ``alert`` set, which a log drain or Render's
log search can match. A spike is a day whose requests pass both
``SPIKE_FACTOR`` times the median of the previous ``BASELINE_DAYS`` days and
``SPIKE_FLOOR``. Each spike is alerted once per day and name.
"""

from __future__ import annotations

import asyncio
import statistics
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.infrastructure.database.models import AIUsageDay
from app.logging.logger import get_logger

logger = get_logger(__name__)

Kind = Literal["feature", "endpoint"]
BASELINE_DAYS = 7
SPIKE_FACTOR = 3
SPIKE_FLOOR = 50
BUDGET_WARNING_SHARE = Decimal("0.8")


@dataclass(frozen=True)
class Usage:
    day: date
    kind: Kind
    name: str
    requests: int = 0
    failures: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Decimal(0)


def is_spike(today: int, previous: Sequence[int]) -> bool:
    """Today's requests against the median of earlier days (missing days count as 0)."""

    padded = [*previous, *[0] * (BASELINE_DAYS - len(previous))][:BASELINE_DAYS]
    return today >= SPIKE_FLOOR and today > SPIKE_FACTOR * statistics.median(padded)


def spikes(rows: Sequence[Usage], day: date) -> list[str]:
    """Names (``kind:name``) whose requests on ``day`` are a spike."""

    found = []
    keys = {(row.kind, row.name) for row in rows if row.day == day}
    for kind, name in sorted(keys):
        counts = {row.day: row.requests for row in rows if (row.kind, row.name) == (kind, name)}
        previous = [counts.get(day - timedelta(days=n), 0) for n in range(1, BASELINE_DAYS + 1)]
        if is_spike(counts.get(day, 0), previous):
            found.append(f"{kind}:{name}")
    return found


class UsageRecorder(ABC):
    """Counts usage and alerts on spikes. Never raises: monitoring mustn't break calls."""

    def __init__(self) -> None:
        self._alerted: set[tuple[date, str]] = set()

    async def record(self, usage: Usage) -> None:
        try:
            requests = await self._add(usage)
            if (usage.day, f"{usage.kind}:{usage.name}") in self._alerted:
                return
            if requests < SPIKE_FLOOR:
                return
            history = await self.between(usage.day - timedelta(days=BASELINE_DAYS), usage.day)
            if f"{usage.kind}:{usage.name}" in spikes(history, usage.day):
                self._alert_spike(usage, requests, history)
        except Exception:
            logger.exception(
                "AI usage not recorded", extra={"operation": "ai_usage", "usage_name": usage.name}
            )

    def _alert_spike(self, usage: Usage, requests: int, history: Sequence[Usage]) -> None:
        key = f"{usage.kind}:{usage.name}"
        self._alerted.add((usage.day, key))
        previous = [
            row.requests
            for row in history
            if (row.kind, row.name) == (usage.kind, usage.name) and row.day != usage.day
        ]
        logger.error(
            "AI usage spike: %s",
            key,
            extra={
                "operation": "ai_usage_alert",
                "alert": "usage_spike",
                "kind": usage.kind,
                "usage_name": usage.name,
                "day": usage.day.isoformat(),
                "requests": requests,
                "previous_days": previous,
            },
        )

    @abstractmethod
    async def _add(self, usage: Usage) -> int:
        """Add to the day's row; the day's requests after adding."""

    @abstractmethod
    async def between(self, first: date, last: date) -> list[Usage]:
        """Rows from ``first`` to ``last`` inclusive."""


@dataclass
class _Totals:
    requests: int = 0
    failures: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = field(default_factory=lambda: Decimal(0))


class MemoryUsageRecorder(UsageRecorder):
    def __init__(self) -> None:
        super().__init__()
        self.rows: dict[tuple[date, str, str], _Totals] = {}

    async def _add(self, usage: Usage) -> int:
        totals = self.rows.setdefault((usage.day, usage.kind, usage.name), _Totals())
        totals.requests += usage.requests
        totals.failures += usage.failures
        totals.input_tokens += usage.input_tokens
        totals.output_tokens += usage.output_tokens
        totals.cost_usd += usage.cost_usd
        return totals.requests

    async def between(self, first: date, last: date) -> list[Usage]:
        return [
            Usage(
                day=day,
                kind=kind,  # type: ignore[arg-type]
                name=name,
                requests=t.requests,
                failures=t.failures,
                input_tokens=t.input_tokens,
                output_tokens=t.output_tokens,
                cost_usd=t.cost_usd,
            )
            for (day, kind, name), t in sorted(self.rows.items())
            if first <= day <= last
        ]


class DatabaseUsageRecorder(UsageRecorder):
    """The ``ai_usage_days`` table, shared by every API process."""

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        super().__init__()
        self._session_factory = session_factory

    async def _add(self, usage: Usage) -> int:
        return await asyncio.to_thread(self._add_sync, usage)

    async def between(self, first: date, last: date) -> list[Usage]:
        return await asyncio.to_thread(self._between, first, last)

    def _add_sync(self, usage: Usage) -> int:
        table = AIUsageDay.__table__
        statement = (
            insert(AIUsageDay)
            .values(
                day=usage.day,
                kind=usage.kind,
                name=usage.name,
                requests=usage.requests,
                failures=usage.failures,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cost_usd=usage.cost_usd,
            )
            .on_conflict_do_update(
                index_elements=[AIUsageDay.day, AIUsageDay.kind, AIUsageDay.name],
                set_={
                    "requests": table.c.requests + usage.requests,
                    "failures": table.c.failures + usage.failures,
                    "input_tokens": table.c.input_tokens + usage.input_tokens,
                    "output_tokens": table.c.output_tokens + usage.output_tokens,
                    "cost_usd": table.c.cost_usd + usage.cost_usd,
                    "updated_at": func.now(),
                },
            )
            .returning(AIUsageDay.requests)
        )
        with self._session_factory() as session, session.begin():
            return int(session.execute(statement).scalar_one())

    def _between(self, first: date, last: date) -> list[Usage]:
        with self._session_factory() as session:
            return load_usage(session, first, last)


def load_usage(session: Session, first: date, last: date) -> list[Usage]:
    """``ai_usage_days`` rows from ``first`` to ``last`` inclusive."""

    rows = session.scalars(
        select(AIUsageDay)
        .where(AIUsageDay.day >= first, AIUsageDay.day <= last)
        .order_by(AIUsageDay.day, AIUsageDay.kind, AIUsageDay.name)
    ).all()
    return [
        Usage(
            day=row.day,
            kind=row.kind,  # type: ignore[arg-type]
            name=row.name,
            requests=row.requests,
            failures=row.failures,
            input_tokens=row.input_tokens,
            output_tokens=row.output_tokens,
            cost_usd=row.cost_usd,
        )
        for row in rows
    ]
