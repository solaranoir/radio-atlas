import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.ai.evidence.models import AnomalySource, Evidence, EvidenceBundle, EvidenceSubject
from app.ai.evidence.ranking import build_bundle, rank
from app.ai.evidence.retrieval import (
    BUILDER_VERSION,
    EvidenceRetriever,
    Retrieval,
    SubjectNotFoundError,
)
from app.analytics.aggregation.jobs import run_hourly_aggregation
from app.analytics.anomalies.config import DEFAULT_SCORING_CONFIG
from app.infrastructure.database.models import (
    AnalyticsBandHourly,
    AnalyticsStationHourly,
    AnomalyEvent,
    Provider,
    SolarCondition,
    Spot,
)

pytestmark = pytest.mark.integration

DAY = datetime(2031, 3, 10, tzinfo=UTC)
HOUR = timedelta(hours=1)
OPENING = DAY + 14 * HOUR


def _event(
    dimension_type: str, dimension_key: str, anomaly_type: str, bucket: datetime = OPENING
) -> AnomalyEvent:
    return AnomalyEvent(
        id=uuid.uuid4(),
        bucket_start=bucket,
        bucket_end=bucket + HOUR,
        resolution="hour",
        anomaly_type=anomaly_type,
        subtype=None,
        severity="major",
        score=0.7,
        dimension_type=dimension_type,
        dimension_key=dimension_key,
        primary_metric="observation_count",
        direction="high",
        robust_z=5.2,
        detector_version=DEFAULT_SCORING_CONFIG.version,
        baseline_version="seasonal-mad-v1.test",
        evidence={
            "explanation": "Reports were well above the usual level.",
            "signals": [
                {
                    "metric": "observation_count",
                    "actual_value": 5,
                    "expected_value": 1.5,
                    "baseline_quality": "sparse",
                }
            ],
            "solar": {"kp_max": 5.0, "storm_level": "G1"},
        },
    )


@pytest.fixture
def seeded(db_session: Session) -> dict[str, AnomalyEvent]:
    for model in (AnomalyEvent, Spot, AnalyticsBandHourly, AnalyticsStationHourly):
        db_session.execute(delete(model))
    db_session.execute(delete(SolarCondition).where(SolarCondition.observed_at >= DAY - HOUR * 48))

    spot_provider = Provider(name=f"spots-{uuid.uuid4()}", display_name="S", provider_type="spot")
    solar_provider = Provider(name=f"solar-{uuid.uuid4()}", display_name="N", provider_type="solar")
    db_session.add_all([spot_provider, solar_provider])
    db_session.flush()

    spots: list[dict[str, Any]] = [
        # The baseline hour before the opening.
        {"minutes": 13 * 60 + 5, "sender": "DX1A", "receiver": "W2XYZ", "snr": -20},
        # The opening hour, 20m FT8: DX1A heard by K1ABC three times, K1ABC by DX1A once.
        {"minutes": 14 * 60 + 5, "sender": "DX1A", "receiver": "K1ABC", "snr": -12},
        {"minutes": 14 * 60 + 15, "sender": "DX1A", "receiver": "K1ABC", "snr": -8},
        {"minutes": 14 * 60 + 25, "sender": "DX1A", "receiver": "K1ABC", "snr": -4},
        {"minutes": 14 * 60 + 35, "sender": "K1ABC", "receiver": "DX1A", "snr": -15},
        {"minutes": 14 * 60 + 45, "sender": "DX1A", "receiver": "W2XYZ", "snr": -18},
        # Same hour, other band: outside a 20m scope.
        {"minutes": 14 * 60 + 50, "sender": "DX1A", "receiver": "K1ABC", "band": "40m"},
    ]
    for index, spot in enumerate(spots):
        db_session.add(
            Spot(
                provider_id=spot_provider.id,
                sequence_number=index,
                sender_callsign=spot["sender"],
                receiver_callsign=spot["receiver"],
                mode="FT8",
                band=spot.get("band", "20m"),
                snr_db=spot.get("snr"),
                frequency_hz=14_074_000 + index,
                observed_at=DAY + timedelta(minutes=spot["minutes"]),
            )
        )
    for observed_at, value in ((DAY + 12 * HOUR, 3.0), (OPENING + timedelta(minutes=10), 5.0)):
        db_session.add(
            SolarCondition(
                provider_id=solar_provider.id,
                observation_type="kp_index",
                observed_at=observed_at,
                value=value,
                unit=None,
                data={},
            )
        )
    db_session.flush()
    for hour in (13, 14):
        run_hourly_aggregation(db_session, bucket_start=DAY + hour * HOUR)

    events = {
        "opening": _event("band", "band=20m|mode=FT8", "propagation"),
        "station": _event("station", "callsign=K1ABC|direction=receiver", "station"),
        "storm": _event("solar", "observation_type=kp_index", "solar"),
        "other_band": _event("band", "band=40m|mode=FT8", "propagation"),
        "earlier": _event("band", "band=20m|mode=FT8", "propagation", OPENING - 6 * HOUR),
    }
    db_session.add_all(events.values())
    db_session.flush()
    return events


def _by_kind(result: Retrieval) -> dict[str, list[Evidence]]:
    grouped: dict[str, list[Evidence]] = {}
    for item in result.items:
        grouped.setdefault(item.kind, []).append(item)
    return grouped


def _metric(item: Evidence, name: str) -> Any:
    return next(metric for metric in item.metrics if metric.name == name).value


def _spot_count(session: Session, item: Evidence) -> int:
    """Resolve an item's observation link against raw spots, as the anomaly API does."""

    link = item.observations
    filters = link.filters
    query = select(func.count(Spot.id)).where(
        Spot.observed_at >= link.start_time, Spot.observed_at < link.end_time
    )
    for column, value in (
        (Spot.band, filters.band),
        (Spot.mode, filters.mode),
        (Spot.sender_callsign, filters.sender),
        (Spot.receiver_callsign, filters.receiver),
    ):
        if value is not None:
            query = query.where(column == value)
    if filters.callsign is not None:
        column = Spot.sender_callsign if filters.direction == "sender" else Spot.receiver_callsign
        query = query.where(column == filters.callsign)
    return session.scalar(query) or 0


def test_anomaly_subject_gathers_scoped_evidence(
    db_session: Session, seeded: dict[str, AnomalyEvent]
) -> None:
    subject = EvidenceSubject(
        type="anomaly",
        anomaly_id=seeded["opening"].id,
        start_time=OPENING,
        end_time=OPENING + HOUR,
        band="20m",
        mode="FT8",
    )

    result = EvidenceRetriever(db_session).retrieve(subject)
    kinds = _by_kind(result)

    # The subject's own event comes first; related events overlap and match the scope.
    anomalies = [item.source.anomaly_id for item in kinds["anomaly"]]  # type: ignore[union-attr]
    assert anomalies[0] == seeded["opening"].id
    assert set(anomalies) == {seeded["opening"].id, seeded["station"].id, seeded["storm"].id}
    opening = kinds["anomaly"][0]
    assert _metric(opening, "observation_count") == 5
    assert opening.confidence.baseline_quality == "sparse"
    assert opening.confidence.level == "medium"

    [band] = kinds["band_activity"]
    assert band.observations.filters.band == "20m"
    assert _metric(band, "observation_count") == 5
    assert _metric(band, "unique_sender_count") == 2

    [statistic] = kinds["statistic"]
    assert _metric(statistic, "observation_count") == 5
    assert _metric(statistic, "opening_strength") == pytest.approx(5 / (1 / 24))

    [kp] = kinds["solar_condition"]
    assert _metric(kp, "kp_latest") == 5.0
    assert [gap.reason for gap in result.gaps] == [
        "No solar_flux readings from 2031-03-09 14:00 to 2031-03-10 15:00 UTC."
    ]

    # The retrieved items form a valid bundle (unique ids, within the cap).
    EvidenceBundle(
        subject=subject,
        items=tuple(result.items),
        gaps=tuple(result.gaps),
        builder_version=BUILDER_VERSION,
        built_at=OPENING + 2 * HOUR,
    )


def test_every_spot_fact_traces_back_to_its_observations(
    db_session: Session, seeded: dict[str, AnomalyEvent]
) -> None:
    subject = EvidenceSubject(
        type="path",
        start_time=OPENING,
        end_time=OPENING + HOUR,
        sender="DX1A",
        receiver="K1ABC",
    )

    result = EvidenceRetriever(db_session).retrieve(subject)

    spot_facts = [
        item
        for item in result.items
        if item.observations.kind == "spots" and item.kind != "anomaly"
    ]
    assert {item.kind for item in spot_facts} == {
        "band_activity",
        "station_activity",
        "path_activity",
    }
    for item in spot_facts:
        assert item.observations.retained
        assert _spot_count(db_session, item) == _metric(item, "observation_count"), item.statement


def test_path_subject_reports_each_direction(
    db_session: Session, seeded: dict[str, AnomalyEvent]
) -> None:
    subject = EvidenceSubject(
        type="path",
        start_time=OPENING,
        end_time=OPENING + HOUR,
        sender="DX1A",
        receiver="K1ABC",
        band="20m",
    )

    paths = _by_kind(EvidenceRetriever(db_session).retrieve(subject))["path_activity"]
    heard = {item.observations.filters.sender: item for item in paths}

    assert _metric(heard["DX1A"], "observation_count") == 3
    assert _metric(heard["DX1A"], "snr_max_db") == -4
    assert heard["DX1A"].statement == (
        "K1ABC heard DX1A 3 times on 20m between 14:05 and 14:25 UTC, "
        "average SNR -8.0 dB (best -4 dB)."
    )
    assert _metric(heard["K1ABC"], "observation_count") == 1
    assert heard["K1ABC"].confidence.level == "low"


def test_long_or_aged_out_paths_become_gaps(
    db_session: Session, seeded: dict[str, AnomalyEvent]
) -> None:
    retriever = EvidenceRetriever(db_session)
    long_window = EvidenceSubject(
        type="path", start_time=DAY, end_time=DAY + 3 * HOUR, sender="DX1A", receiver="K1ABC"
    )
    aged_out = EvidenceSubject(
        type="path",
        start_time=DAY - timedelta(days=2),
        end_time=DAY - timedelta(days=2) + HOUR,
        sender="DX1A",
        receiver="K1ABC",
    )

    long_gaps = [gap.reason for gap in retriever.retrieve(long_window).gaps]
    aged = retriever.retrieve(aged_out)

    assert any("an hour or less" in reason for reason in long_gaps)
    assert any("aged out" in reason for reason in (gap.reason for gap in aged.gaps))
    assert not any(item.kind == "path_activity" for item in aged.items)


def test_window_without_data_reports_gaps(
    db_session: Session, seeded: dict[str, AnomalyEvent]
) -> None:
    quiet = DAY - timedelta(days=1)
    subject = EvidenceSubject(
        type="window", start_time=quiet, end_time=quiet + HOUR, band="10m", callsign="K1ABC"
    )

    result = EvidenceRetriever(db_session).retrieve(subject)

    assert result.items == []
    assert {gap.kind for gap in result.gaps} == {
        "band_activity",
        "station_activity",
        "solar_condition",
    }


def test_unknown_anomaly_is_an_error(db_session: Session, seeded: dict[str, AnomalyEvent]) -> None:
    subject = EvidenceSubject(
        type="anomaly", anomaly_id=uuid.uuid4(), start_time=OPENING, end_time=OPENING + HOUR
    )

    with pytest.raises(SubjectNotFoundError):
        EvidenceRetriever(db_session).retrieve(subject)


def test_bundle_ranks_retrieved_evidence(
    db_session: Session, seeded: dict[str, AnomalyEvent]
) -> None:
    subject = EvidenceSubject(
        type="anomaly",
        anomaly_id=seeded["opening"].id,
        start_time=OPENING,
        end_time=OPENING + HOUR,
        band="20m",
        mode="FT8",
    )
    retrieval = EvidenceRetriever(db_session).retrieve(subject)

    ranked = rank(retrieval)
    bundle = build_bundle(retrieval, built_at=OPENING + 2 * HOUR)

    # The subject's anomaly is pinned first; the rest follow by score.
    assert bundle.items[0].source == AnomalySource(
        anomaly_id=seeded["opening"].id, detector_version=DEFAULT_SCORING_CONFIG.version
    )
    scores = [entry.score for entry in ranked[1:]]
    assert scores == sorted(scores, reverse=True)
    assert list(bundle.items) == [entry.item for entry in ranked]
    assert len(bundle.items) == len(retrieval.items)
    # Five reports is too few to rely on, so the hour's band activity ranks last.
    assert bundle.items[-1].kind == "band_activity"
    assert bundle.items[-1].confidence.level == "low"
    statistic = next(item for item in bundle.items if item.kind == "statistic")
    assert "average of 0.042 per hour" in statistic.statement
