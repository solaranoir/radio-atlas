from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, insert, select, update
from sqlalchemy.orm import Session

from app.analytics.anomalies.config import DEFAULT_SCORING_CONFIG
from app.analytics.anomalies.detection import refresh_anomalies, score_window
from app.analytics.anomalies.persistence import anomaly_id
from app.analytics.anomalies.service import refresh_baselines
from app.infrastructure.database.models import (
    AnalyticsBandHourly,
    AnalyticsStationDaily,
    AnalyticsStationHourly,
    AnomalyBaseline,
    AnomalyEvent,
    Provider,
    SolarCondition,
)

CONFIG = DEFAULT_SCORING_CONFIG
DAY = datetime(2031, 7, 15, tzinfo=UTC)
WINDOW_END = DAY + timedelta(hours=18)
SPIKE = DAY + timedelta(hours=14)
OUTAGE = DAY + timedelta(hours=10)
STORM = DAY + timedelta(hours=3)


def _normal(bucket: datetime) -> int:
    return 300 + 200 * (bucket.hour in range(12, 20)) + bucket.day % 7


def _band_row(bucket: datetime, count: int, band: str = "20m") -> dict[str, Any]:
    return {
        "bucket_start": bucket,
        "band": band,
        "mode": "FT8",
        "observation_count": count,
        "unique_sender_count": max(count // 4, 1),
        "unique_receiver_count": max(count // 6, 1),
        "snr_sample_count": count,
        "snr_min_db": -20,
        "snr_max_db": 5,
        "snr_avg_db": -9.5,
    }


def _station_row(bucket: datetime, count: int) -> dict[str, Any]:
    return {
        "bucket_start": bucket,
        "station_id": None,
        "callsign": "K1ABC",
        "direction": "receiver",
        "observation_count": count,
        "unique_counterparty_count": max(count // 3, 1),
        "snr_sample_count": count,
        "snr_min_db": -20,
        "snr_max_db": 5,
        "snr_avg_db": -11.0,
    }


@pytest.fixture
def seeded(db_session: Session) -> Session:
    history = [DAY - timedelta(hours=n) for n in range(1, 29 * 24 + 1)]
    today = [DAY + timedelta(hours=n) for n in range(18) if DAY + timedelta(hours=n) != OUTAGE]
    band = [_band_row(h, _normal(h)) for h in history + today if h != SPIKE]
    band.append(_band_row(SPIKE, _normal(SPIKE) * 30))
    db_session.execute(insert(AnalyticsBandHourly), band)
    db_session.execute(
        insert(AnalyticsStationHourly), [_station_row(h, 40) for h in history + today]
    )
    db_session.execute(
        insert(AnalyticsStationDaily),
        [_station_row(DAY - timedelta(days=n), 960) for n in range(1, 8)],
    )

    provider = Provider(
        name="anomaly_detection_provider",
        display_name="Anomaly Detection Provider",
        provider_type="solar",
    )
    db_session.add(provider)
    db_session.flush()
    db_session.execute(
        insert(SolarCondition),
        [
            {
                "provider_id": provider.id,
                "observation_type": "kp_index",
                "observed_at": STORM + timedelta(minutes=m),
                "value": v,
                "unit": None,
                "data": {},
            }
            for m, v in ((10, 4.0), (40, 7.0))
        ],
    )

    refresh_baselines(db_session, as_of=DAY, config=CONFIG.baseline)
    db_session.flush()
    return db_session


def _events(session: Session) -> list[AnomalyEvent]:
    return list(
        session.execute(
            select(AnomalyEvent)
            .where(AnomalyEvent.bucket_start >= DAY, AnomalyEvent.bucket_start < WINDOW_END)
            .order_by(AnomalyEvent.bucket_start, AnomalyEvent.dimension_key)
        ).scalars()
    )


def _refresh(session: Session) -> int:
    result = refresh_anomalies(session, resolution="hour", start=DAY, end=WINDOW_END)
    session.flush()
    session.expire_all()
    return result.persisted


def test_detects_opening_and_storm_with_evidence(seeded: Session) -> None:
    _refresh(seeded)
    events = _events(seeded)

    assert [(e.bucket_start, e.anomaly_type) for e in events] == [
        (STORM, "solar"),
        (SPIKE, "propagation"),
    ]
    storm, opening = events
    assert storm.severity == "major"
    assert storm.evidence["solar"] == {"kp_max": 7.0, "storm_level": "G3"}

    assert opening.dimension_key == "band=20m|mode=FT8"
    assert opening.direction == "high"
    assert opening.primary_metric == "observation_count"
    assert opening.robust_z is not None and opening.robust_z > CONFIG.signal_z
    assert opening.severity in {"minor", "major", "critical"}
    assert opening.detector_version == CONFIG.version
    assert opening.evidence["agreeing_signals"] >= 3
    assert opening.evidence["baseline_as_of"] == DAY.isoformat()
    signal = next(s for s in opening.evidence["signals"] if s["metric"] == "observation_count")
    assert signal["actual_value"] == pytest.approx(_normal(SPIKE) * 30)
    assert signal["sample_count"] >= 8


def test_rescoring_is_idempotent_with_stable_ids(seeded: Session) -> None:
    _refresh(seeded)
    first = [(e.id, e.score, e.evidence) for e in _events(seeded)]

    _refresh(seeded)
    second = [(e.id, e.score, e.evidence) for e in _events(seeded)]

    assert first == second
    candidates = score_window(seeded, resolution="hour", start=DAY, end=WINDOW_END).candidates
    stored_ids = {e.id for e in _events(seeded)}
    assert {anomaly_id(c) for c in candidates} >= stored_ids


def test_late_data_that_removes_the_spike_removes_the_event(seeded: Session) -> None:
    _refresh(seeded)
    seeded.execute(
        update(AnalyticsBandHourly)
        .where(AnalyticsBandHourly.bucket_start == SPIKE, AnalyticsBandHourly.band == "20m")
        .values(**{k: v for k, v in _band_row(SPIKE, _normal(SPIKE)).items() if k != "band"})
    )

    _refresh(seeded)

    assert [e.anomaly_type for e in _events(seeded)] == ["solar"]


def test_missing_baselines_never_erase_stored_events(seeded: Session) -> None:
    _refresh(seeded)
    seeded.execute(delete(AnomalyBaseline))

    result = refresh_anomalies(seeded, resolution="hour", start=DAY, end=WINDOW_END)
    seeded.flush()
    seeded.expire_all()

    assert result.missing_baselines
    assert result.radio_buckets == ()
    assert [e.anomaly_type for e in _events(seeded)] == ["solar", "propagation"]


def test_outage_hour_is_not_scored_as_a_drop(seeded: Session) -> None:
    result = score_window(seeded, resolution="hour", start=DAY, end=WINDOW_END)

    assert OUTAGE not in result.radio_buckets
    assert result.scored_buckets == 17
    assert all(c.bucket_start != OUTAGE for c in result.candidates)


def test_computed_baselines_match_stored_for_the_same_day(seeded: Session) -> None:
    stored = score_window(seeded, resolution="hour", start=DAY, end=WINDOW_END)
    computed = score_window(
        seeded, resolution="hour", start=DAY, end=WINDOW_END, baseline_source="computed"
    )

    assert computed.candidates == stored.candidates
