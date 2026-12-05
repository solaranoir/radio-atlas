"""The stored daily budget against Postgres."""

from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, delete
from sqlalchemy.orm import Session, sessionmaker

from app.ai.guard.budget import DatabaseSpendLedger
from app.config import Settings
from app.infrastructure.database.models import AISpendDay

# Far from any real day, so tests never touch real spend.
DAY = date(1999, 1, 1)
OTHER_DAY = date(1999, 1, 2)
BUDGET = Decimal("2.00")


@pytest.fixture
def sessions() -> Iterator[Callable[[], Session]]:
    engine = create_engine(Settings().radio_atlas_database_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def clean() -> None:
        with factory() as session, session.begin():
            session.execute(delete(AISpendDay).where(AISpendDay.day.in_([DAY, OTHER_DAY])))

    clean()
    yield factory
    clean()
    engine.dispose()


def row(sessions: Callable[[], Session], day: date = DAY) -> AISpendDay | None:
    with sessions() as session:
        return session.get(AISpendDay, day)


async def test_charges_add_up_and_stop_at_the_budget(sessions: Callable[[], Session]) -> None:
    ledger = DatabaseSpendLedger(sessions)

    assert await ledger.try_charge(DAY, Decimal("1.50"), budget=BUDGET)
    assert await ledger.try_charge(DAY, Decimal("0.50"), budget=BUDGET)
    assert not await ledger.try_charge(DAY, Decimal("0.000001"), budget=BUDGET)

    stored = row(sessions)
    assert stored is not None
    assert stored.spent_usd == Decimal("2.00")
    assert stored.attempt_count == 2
    assert stored.refused_count == 1
    assert await ledger.spent(OTHER_DAY) == 0


async def test_refunds_settle_a_charge(sessions: Callable[[], Session]) -> None:
    ledger = DatabaseSpendLedger(sessions)

    await ledger.try_charge(DAY, Decimal("0.001500"), budget=BUDGET)
    await ledger.refund(DAY, Decimal("0.001234"))

    assert await ledger.spent(DAY) == Decimal("0.000266")


async def test_a_charge_larger_than_the_budget_is_refused(
    sessions: Callable[[], Session],
) -> None:
    ledger = DatabaseSpendLedger(sessions)

    assert not await ledger.try_charge(DAY, Decimal("2.01"), budget=BUDGET)

    stored = row(sessions)
    assert stored is not None and stored.spent_usd == 0 and stored.refused_count == 1


def test_concurrent_charges_never_pass_the_budget(sessions: Callable[[], Session]) -> None:
    ledger = DatabaseSpendLedger(sessions)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(
            pool.map(lambda _: ledger._try_charge(DAY, Decimal("0.30"), BUDGET), range(20))
        )

    assert results.count(True) == 6
    stored = row(sessions)
    assert stored is not None
    assert stored.spent_usd == Decimal("1.80")
    assert stored.attempt_count == 6
    assert stored.refused_count == 14
