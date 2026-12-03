from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain import SolarObservation
from app.infrastructure.database.models import SolarCondition
from app.ingestion.persistence import ensure_providers, persist_observation

pytestmark = pytest.mark.integration

FIRST = datetime(2031, 7, 1, 12, tzinfo=UTC)


def _observation(kind: str, at: datetime, value: float) -> SolarObservation:
    return SolarObservation(
        provider="noaa",
        observation_type=kind,
        observed_at=at,
        value=value,
        data={"grid": [[0, 0, value]]},
    )


def _rows(session: Session, kind: str) -> list[tuple[datetime, float | None, dict[str, object]]]:
    rows = session.execute(
        select(SolarCondition.observed_at, SolarCondition.value, SolarCondition.data)
        .where(SolarCondition.observation_type == kind, SolarCondition.observed_at >= FIRST)
        .order_by(SolarCondition.observed_at)
    )
    return [(at, value, data) for at, value, data in rows]


def test_only_the_newest_aurora_row_keeps_its_grid(db_session: Session) -> None:
    ensure_providers(db_session)
    for minutes, value in ((0, 1.0), (5, 2.0), (10, 3.0)):
        persist_observation(
            db_session, _observation("aurora", FIRST + timedelta(minutes=minutes), value)
        )
    db_session.flush()

    assert _rows(db_session, "aurora") == [
        (FIRST, 1.0, {}),
        (FIRST + timedelta(minutes=5), 2.0, {}),
        (FIRST + timedelta(minutes=10), 3.0, {"grid": [[0, 0, 3.0]]}),
    ]


def test_other_solar_types_keep_every_payload(db_session: Session) -> None:
    ensure_providers(db_session)
    for minutes in (0, 5):
        persist_observation(
            db_session, _observation("kp_index", FIRST + timedelta(minutes=minutes), 2.0)
        )
    db_session.flush()

    assert [data for _, _, data in _rows(db_session, "kp_index")] == [
        {"grid": [[0, 0, 2.0]]},
        {"grid": [[0, 0, 2.0]]},
    ]
