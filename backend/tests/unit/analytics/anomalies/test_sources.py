import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Select
from sqlalchemy.dialects import postgresql

from app.analytics.anomalies.sources import solar_query, source_spec, spot_query
from app.infrastructure.database.models import AnomalyEvent

START = datetime(2026, 11, 20, 14, tzinfo=UTC)


def _event(dimension_type: str, dimension_key: str) -> AnomalyEvent:
    return AnomalyEvent(
        id=uuid.uuid4(),
        bucket_start=START,
        bucket_end=START + timedelta(hours=1),
        dimension_type=dimension_type,
        dimension_key=dimension_key,
    )


def _sql(query: Select[Any]) -> str:
    return str(query.compile(dialect=postgresql.dialect()))  # type: ignore[no-untyped-call]


def test_band_event_filters_spots_by_band_and_mode() -> None:
    spec = source_spec(_event("band", "band=20m|mode=FT8"))

    assert spec.kind == "spots"
    assert spec.filters == {"band": "20m", "mode": "FT8"}
    assert (spec.start_time, spec.end_time) == (START, START + timedelta(hours=1))
    sql = _sql(spot_query(spec))
    assert "spots.band =" in sql and "spots.mode =" in sql
    assert "spots.observed_at <" in sql  # half-open end


@pytest.mark.parametrize(
    ("direction", "column"), [("sender", "sender_callsign"), ("receiver", "receiver_callsign")]
)
def test_station_event_filters_on_its_direction(direction: str, column: str) -> None:
    spec = source_spec(_event("station", f"callsign=K1ABC|direction={direction}"))

    assert spec.filters == {"callsign": "K1ABC", "direction": direction}
    assert f"spots.{column} =" in _sql(spot_query(spec))


def test_solar_event_links_to_solar_conditions() -> None:
    spec = source_spec(_event("solar", "observation_type=kp_index"))

    assert spec.kind == "solar_conditions"
    assert spec.filters == {"observation_type": "kp_index"}
    assert "solar_conditions.observation_type =" in _sql(solar_query(spec))
    with pytest.raises(ValueError):
        spot_query(spec)
