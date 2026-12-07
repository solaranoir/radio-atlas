"""Loading forecast inputs from the rollups (Story 5.1)."""

from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.forecast.history import active_bands, load_inputs
from app.forecast.models import BandTarget, StationTarget
from app.forecast.outcomes import HourlyActivity
from tests.integration.analytics.test_evidence_scenarios import DAY, HOUR, Seed

pytestmark = pytest.mark.integration


def test_band_history_is_the_target_window_only(db_session: Session) -> None:
    seed = Seed(db_session)
    through = DAY + 10 * HOUR
    seed.band(through - 25 * HOUR, "10m", "FT8", 99)  # Before the window.
    seed.band(through - 2 * HOUR, "10m", "FT8", 40)
    seed.band(through - HOUR, "10m", "FT8", 60)
    seed.band(through, "10m", "FT8", 999)  # Not yet complete at as_of.
    seed.band(through - HOUR, "10m", "CW", 7)  # Another mode.
    seed.band(through - HOUR, "15m", "FT8", 8)  # Another band.
    seed.solar(through - 3 * HOUR, "kp_index", 4.33)
    seed.solar(through - 2 * HOUR, "solar_flux", 150.0)
    seed.solar(through + HOUR, "kp_index", 9.0)  # The future.
    seed.flush()

    inputs = load_inputs(
        db_session, BandTarget(band="10m", mode="FT8"), through - 24 * HOUR, through
    )

    assert list(inputs.activity) == [
        HourlyActivity(through - 2 * HOUR, 40, 2),
        HourlyActivity(through - HOUR, 60, 3),
    ]
    assert [(r.observation_type, r.value) for r in inputs.solar] == [
        ("kp_index", 4.33),
        ("solar_flux", 150.0),
    ]
    assert inputs.ingestion_start == through - 25 * HOUR
    # Collected: hours any band had a rollup. The 10m CW and 15m rows count.
    assert inputs.collected == frozenset({through - 2 * HOUR, through - HOUR})
    assert inputs.known(through - HOUR) and not inputs.known(through - 3 * HOUR)


def test_station_history(db_session: Session) -> None:
    seed = Seed(db_session)
    through = DAY + 10 * HOUR
    seed.station(through - HOUR, "K1ABC", "receiver", 25)
    seed.station(through - HOUR, "K1ABC", "sender", 3)
    seed.flush()

    inputs = load_inputs(
        db_session,
        StationTarget(callsign="k1abc", direction="receiver"),
        through - timedelta(days=1),
        through,
    )

    assert list(inputs.activity) == [HourlyActivity(through - HOUR, 25, 5)]


def test_active_bands_are_those_heard_since(db_session: Session) -> None:
    seed = Seed(db_session)
    seed.band(DAY - HOUR, "6m", "FT8", 5)  # Too long ago.
    seed.band(DAY, "15m", "FT8", 8)
    seed.band(DAY + HOUR, "10m", "FT8", 9)
    seed.band(DAY + 2 * HOUR, "10m", "FT8", 9)
    seed.band(DAY + 2 * HOUR, "10m", "CW", 3)
    seed.flush()

    assert active_bands(db_session, DAY) == [("10m", "CW"), ("10m", "FT8"), ("15m", "FT8")]
