"""AI usage in Postgres and ``GET /health/ai`` (Phase 4 Story 10.2)."""

from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, create_engine, delete
from sqlalchemy.orm import Session, sessionmaker

from app.ai.guard.usage import DatabaseUsageRecorder, Usage, load_usage
from app.api.dependencies import get_db
from app.config import Settings, get_settings
from app.infrastructure.database.models import AISpendDay, AIUsageDay
from app.main import create_app

# Far from any real day, so the recorder tests never touch real usage.
DAY = date(1999, 1, 1)


@pytest.fixture
def sessions() -> Iterator[Callable[[], Session]]:
    engine = create_engine(Settings().radio_atlas_database_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def clean() -> None:
        with factory() as session, session.begin():
            session.execute(delete(AIUsageDay).where(AIUsageDay.day == DAY))

    clean()
    yield factory
    clean()
    engine.dispose()


async def test_the_database_recorder_adds_calls_up_per_day_and_name(
    sessions: Callable[[], Session],
) -> None:
    recorder = DatabaseUsageRecorder(sessions)
    story = Usage(DAY, "feature", "qso_story", 1, 0, 3_000, 400, Decimal("0.004600"))

    await recorder.record(story)
    await recorder.record(Usage(DAY, "feature", "qso_story", 1, 1, 2_500, 0, Decimal("0.002500")))
    await recorder.record(Usage(DAY, "endpoint", "POST /api/v1/qso-stories", 2, 1))

    with sessions() as session:
        rows = load_usage(session, DAY, DAY)
    assert rows == [
        Usage(DAY, "endpoint", "POST /api/v1/qso-stories", 2, 1, 0, 0, Decimal("0.000000")),
        Usage(DAY, "feature", "qso_story", 2, 1, 5_500, 400, Decimal("0.007100")),
    ]
    assert await recorder.between(DAY, DAY) == rows


# /health/ai reads today's rows. Each test writes them inside a transaction
# that is rolled back, so nothing real is changed or seen.


@pytest.fixture
def connection() -> Iterator[Connection]:
    engine = create_engine(Settings().radio_atlas_database_url)
    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection)
        session.execute(delete(AIUsageDay).where(AIUsageDay.day >= today() - timedelta(days=7)))
        session.execute(delete(AISpendDay).where(AISpendDay.day >= today() - timedelta(days=7)))
        session.flush()
        session.close()
        yield connection
        transaction.rollback()
    engine.dispose()


def today() -> date:
    return datetime.now(UTC).date()


def health(connection: Connection, **settings: Any) -> Any:
    def database() -> Iterator[Session]:
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()

    app = create_app()
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_settings] = lambda: Settings(
        radio_atlas_ai_daily_budget_usd=Decimal("2.00"), **settings
    )
    response = TestClient(app).get("/health/ai")
    assert response.status_code == 200, response.text
    return response.json()


def add(connection: Connection, *rows: object) -> None:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
        session.add_all(rows)
        session.commit()


def spend(day: date, spent: str, attempts: int = 1, refused: int = 0) -> AISpendDay:
    return AISpendDay(
        day=day, spent_usd=Decimal(spent), attempt_count=attempts, refused_count=refused
    )


def usage(day: date, requests: int, name: str = "qso_story", kind: str = "feature") -> AIUsageDay:
    return AIUsageDay(
        day=day,
        kind=kind,
        name=name,
        requests=requests,
        failures=0,
        input_tokens=requests * 3_000,
        output_tokens=requests * 400,
        cost_usd=Decimal("0.0046") * requests,
    )


def test_a_quiet_day_is_ok_or_disabled(connection: Connection) -> None:
    body = health(connection, radio_atlas_qso_stories_enabled=False)
    assert body["status"] == "disabled"
    assert body["alerts"] == []
    assert body["budget"] == {
        "day": today().isoformat(),
        "budget_usd": "2.00",
        "spent_usd": "0",
        "remaining_usd": "2.00",
        "used_share": 0.0,
        "attempts": 0,
        "refused": 0,
    }
    assert [d["day"] for d in body["last_7_days"]] == [
        (today() - timedelta(days=n)).isoformat() for n in range(6, -1, -1)
    ]

    add(connection, spend(today(), "0.250000", attempts=40), usage(today(), 40))
    add(connection, usage(today(), 40, "POST /api/v1/qso-stories", "endpoint"))
    body = health(connection, radio_atlas_qso_stories_enabled=True)
    assert body["status"] == "ok"
    assert body["budget"]["spent_usd"] == "0.250000"
    assert body["budget"]["used_share"] == 0.125
    assert body["features"] == [
        {
            "name": "qso_story",
            "requests": 40,
            "failures": 0,
            "input_tokens": 120_000,
            "output_tokens": 16_000,
            "cost_usd": "0.184000",
        }
    ]
    assert [e["name"] for e in body["endpoints"]] == ["POST /api/v1/qso-stories"]
    assert body["last_7_days"][-1] == {
        "day": today().isoformat(),
        "spent_usd": "0.250000",
        "requests": 40,
    }


def test_spending_past_80_percent_warns(connection: Connection) -> None:
    add(connection, spend(today(), "1.700000", attempts=300))
    body = health(connection, radio_atlas_qso_stories_enabled=True)
    assert body["status"] == "warning"
    assert body["alerts"] == ["Spend is 85% of the daily budget"]
    assert body["budget"]["remaining_usd"] == "0.300000"


def test_a_refused_call_means_the_budget_is_exhausted(connection: Connection) -> None:
    add(connection, spend(today(), "2.000000", attempts=420, refused=3))
    body = health(connection, radio_atlas_qso_stories_enabled=True)
    assert body["status"] == "exhausted"
    assert body["alerts"] == [
        "The budget refused 3 call(s) today",
        "Spend is 100% of the daily budget",
    ]
    assert body["budget"]["remaining_usd"] == "0.000000"


def test_a_spike_against_the_last_week_alerts(connection: Connection) -> None:
    add(connection, *(usage(today() - timedelta(days=n), 10) for n in range(1, 8)))
    add(connection, usage(today(), 60))
    body = health(connection, radio_atlas_qso_stories_enabled=True)
    assert body["status"] == "warning"
    assert body["alerts"] == ["Usage spike: feature:qso_story"]
    assert [d["requests"] for d in body["last_7_days"]] == [10, 10, 10, 10, 10, 10, 60]
