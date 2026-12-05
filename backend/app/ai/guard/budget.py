"""The daily AI budget (ADR-011): $2 per UTC day across every model call.

An attempt is charged its worst case (``ModelPrice.worst_case``) before it is
sent, in one atomic statement that refuses the charge if it would take the
day past the budget. So concurrent requests can never overspend together.
Once the real usage is known, the difference is refunded. A failed attempt
keeps its worst-case charge, since what was billed is unknown; retries are
charged like first attempts.
"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Callable
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.infrastructure.database.models import AISpendDay


class SpendLedger(ABC):
    @abstractmethod
    async def try_charge(self, day: date, amount: Decimal, *, budget: Decimal) -> bool:
        """Add ``amount`` to the day's spend unless that would pass ``budget``."""

    @abstractmethod
    async def refund(self, day: date, amount: Decimal) -> None:
        """Return part of an earlier charge."""

    @abstractmethod
    async def spent(self, day: date) -> Decimal: ...


class MemorySpendLedger(SpendLedger):
    """For tests and development. Not shared between processes."""

    def __init__(self) -> None:
        self.days: dict[date, Decimal] = {}
        self.attempts: dict[date, int] = {}
        self.refused: dict[date, int] = {}
        self._lock = asyncio.Lock()

    async def try_charge(self, day: date, amount: Decimal, *, budget: Decimal) -> bool:
        async with self._lock:
            total = self.days.get(day, Decimal(0)) + amount
            if total > budget:
                self.refused[day] = self.refused.get(day, 0) + 1
                return False
            self.days[day] = total
            self.attempts[day] = self.attempts.get(day, 0) + 1
            return True

    async def refund(self, day: date, amount: Decimal) -> None:
        async with self._lock:
            self.days[day] = max(self.days.get(day, Decimal(0)) - amount, Decimal(0))

    async def spent(self, day: date) -> Decimal:
        return self.days.get(day, Decimal(0))


class DatabaseSpendLedger(SpendLedger):
    """The ``ai_spend_days`` table, shared by every API process."""

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    async def try_charge(self, day: date, amount: Decimal, *, budget: Decimal) -> bool:
        return await asyncio.to_thread(self._try_charge, day, amount, budget)

    async def refund(self, day: date, amount: Decimal) -> None:
        await asyncio.to_thread(self._refund, day, amount)

    async def spent(self, day: date) -> Decimal:
        return await asyncio.to_thread(self._spent, day)

    def _try_charge(self, day: date, amount: Decimal, budget: Decimal) -> bool:
        if amount > budget:
            charged = False
        else:
            table = AISpendDay.__table__
            values = insert(AISpendDay).values(
                day=day, spent_usd=amount, attempt_count=1, refused_count=0
            )
            statement = values.on_conflict_do_update(
                index_elements=[AISpendDay.day],
                set_={
                    "spent_usd": table.c.spent_usd + amount,
                    "attempt_count": table.c.attempt_count + 1,
                    "updated_at": func.now(),
                },
                where=table.c.spent_usd + amount <= budget,
            ).returning(AISpendDay.day)
            with self._session_factory() as session, session.begin():
                charged = session.execute(statement).first() is not None
        if not charged:
            self._count_refusal(day)
        return charged

    def _count_refusal(self, day: date) -> None:
        table = AISpendDay.__table__
        statement = insert(AISpendDay).values(
            day=day, spent_usd=Decimal(0), attempt_count=0, refused_count=1
        )
        statement = statement.on_conflict_do_update(
            index_elements=[AISpendDay.day],
            set_={"refused_count": table.c.refused_count + 1, "updated_at": func.now()},
        )
        with self._session_factory() as session, session.begin():
            session.execute(statement)

    def _refund(self, day: date, amount: Decimal) -> None:
        table = AISpendDay.__table__
        statement = (
            update(AISpendDay)
            .where(AISpendDay.day == day)
            .values(
                spent_usd=func.greatest(table.c.spent_usd - amount, 0),
                updated_at=func.now(),
            )
        )
        with self._session_factory() as session, session.begin():
            session.execute(statement)

    def _spent(self, day: date) -> Decimal:
        with self._session_factory() as session:
            value = session.scalar(select(AISpendDay.spent_usd).where(AISpendDay.day == day))
        return value if value is not None else Decimal(0)
