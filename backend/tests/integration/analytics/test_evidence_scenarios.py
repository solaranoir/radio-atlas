"""The evidence engine on seeded scenarios modelled on real event types.

Each scenario seeds rollups, anomaly events and solar readings the way the
pipeline leaves them (rollups and anomalies outlive raw spots, so most
scenarios need no spots), then checks what a story would be built from:
which evidence is retrieved, how it ranks, its confidence, and the gaps.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.ai.evidence.models import MAX_BUNDLE_ITEMS, EvidenceBundle, EvidenceSubject
from app.ai.evidence.ranking import build_bundle, rank
from app.ai.evidence.retrieval import EvidenceRetriever
from app.analytics.anomalies.config import DEFAULT_SCORING_CONFIG
from app.infrastructure.database.models import (
    AnalyticsBandDaily,
    AnalyticsBandHourly,
    AnalyticsStationDaily,
    AnalyticsStationHourly,
    AnomalyEvent,
    Provider,
    SolarCondition,
    Spot,
)

pytestmark = pytest.mark.integration

HOUR = timedelta(hours=1)
DAY = datetime(2031, 5, 12, tzinfo=UTC)


class Seed:
    """Writes rollups, anomalies and readings for one scenario."""

    def __init__(self, session: Session) -> None:
        self.session = session
        for model in (
            AnomalyEvent,
            Spot,
            SolarCondition,
            AnalyticsBandHourly,
            AnalyticsBandDaily,
            AnalyticsStationHourly,
            AnalyticsStationDaily,
        ):
            session.execute(delete(model))
        self.solar_provider = Provider(
            name=f"solar-{uuid.uuid4()}", display_name="N", provider_type="solar"
        )
        self.spot_provider = Provider(
            name=f"spots-{uuid.uuid4()}", display_name="S", provider_type="spot"
        )
        session.add_all([self.solar_provider, self.spot_provider])
        session.flush()

    def band(self, bucket: datetime, band: str, mode: str, count: int, snr: float = -12.0) -> None:
        self.session.add(
            AnalyticsBandHourly(
                bucket_start=bucket,
                band=band,
                mode=mode,
                observation_count=count,
                unique_sender_count=max(count // 20, 1),
                unique_receiver_count=max(count // 40, 1),
                snr_sample_count=count,
                snr_min_db=-24,
                snr_max_db=10,
                snr_avg_db=snr,
            )
        )

    def station(self, bucket: datetime, callsign: str, direction: str, count: int) -> None:
        self.session.add(
            AnalyticsStationHourly(
                bucket_start=bucket,
                station_id=None,
                callsign=callsign,
                direction=direction,
                observation_count=count,
                unique_counterparty_count=max(count // 5, 1),
                snr_sample_count=count,
                snr_min_db=-20,
                snr_max_db=0,
                snr_avg_db=-10.0,
            )
        )

    def solar(self, at: datetime, observation_type: str, value: float) -> None:
        self.session.add(
            SolarCondition(
                provider_id=self.solar_provider.id,
                observation_type=observation_type,
                observed_at=at,
                value=value,
                unit=None,
                data={},
            )
        )

    def spot(self, at: datetime) -> None:
        self.session.add(
            Spot(
                provider_id=self.spot_provider.id,
                sequence_number=int(at.timestamp()),
                sender_callsign="DX1A",
                receiver_callsign="K1ABC",
                mode="FT8",
                band="20m",
                snr_db=-10,
                frequency_hz=14_074_000,
                observed_at=at,
            )
        )

    def anomaly(
        self,
        bucket: datetime,
        dimension_type: str,
        dimension_key: str,
        *,
        anomaly_type: str,
        severity: str = "major",
        score: float = 0.7,
        direction: str = "high",
        actual: float | None = None,
        expected: float | None = None,
        baseline_quality: str = "sufficient",
        kp_max: float | None = None,
        explanation: str = "Activity differed from the usual level.",
    ) -> AnomalyEvent:
        signals: list[dict[str, Any]] = []
        if actual is not None:
            signals.append(
                {
                    "metric": "observation_count",
                    "actual_value": actual,
                    "expected_value": expected,
                    "baseline_quality": baseline_quality,
                }
            )
        event = AnomalyEvent(
            id=uuid.uuid4(),
            bucket_start=bucket,
            bucket_end=bucket + HOUR,
            resolution="hour",
            anomaly_type=anomaly_type,
            subtype=None,
            severity=severity,
            score=score,
            dimension_type=dimension_type,
            dimension_key=dimension_key,
            primary_metric="observation_count" if signals else "kp_index",
            direction=direction,
            robust_z=-6.0 if direction == "low" else 6.0,
            detector_version=DEFAULT_SCORING_CONFIG.version,
            baseline_version="seasonal-mad-v1.test",
            evidence={
                "signals": signals,
                "solar": {"kp_max": kp_max} if kp_max is not None else None,
                "explanation": explanation,
            },
        )
        self.session.add(event)
        return event

    def flush(self) -> None:
        self.session.flush()


def _bundle(session: Session, subject: EvidenceSubject) -> EvidenceBundle:
    retrieval = EvidenceRetriever(session).retrieve(subject)
    return build_bundle(retrieval, built_at=subject.end_time + HOUR)


def _metric(item: Any, name: str) -> Any:
    return next(metric for metric in item.metrics if metric.name == name).value


def test_geomagnetic_storm_blackout(db_session: Session) -> None:
    """A G4 storm wipes out 20m: the drop, its baseline and the Sun lead the bundle."""

    seed = Seed(db_session)
    blackout = DAY + 10 * HOUR
    for hour in range(1, 25):
        seed.band(blackout - hour * HOUR, "20m", "FT8", 4000)
    seed.band(blackout, "20m", "FT8", 300, snr=-19.5)
    seed.band(blackout, "40m", "FT8", 2500)
    for at, value in ((blackout - HOUR, 7.67), (blackout + timedelta(minutes=30), 8.33)):
        seed.solar(at, "kp_index", value)
    seed.solar(blackout - 6 * HOUR, "solar_flux", 182.0)
    drop = seed.anomaly(
        blackout,
        "band",
        "band=20m|mode=FT8",
        anomaly_type="propagation",
        score=0.88,
        direction="low",
        actual=300,
        expected=4000,
        kp_max=8.33,
        explanation="20m FT8 reports fell to 8% of the usual level during a G4 storm.",
    )
    storm = seed.anomaly(
        blackout,
        "solar",
        "observation_type=kp_index",
        anomaly_type="solar",
        severity="critical",
        score=0.93,
        kp_max=8.33,
        explanation="Geomagnetic storm level G4 (Kp 8.33).",
    )
    seed.flush()

    bundle = _bundle(
        db_session,
        EvidenceSubject(
            type="anomaly",
            anomaly_id=drop.id,
            start_time=blackout,
            end_time=blackout + HOUR,
            band="20m",
            mode="FT8",
        ),
    )
    kinds = [item.kind for item in bundle.items]

    assert bundle.items[0].source.type == "anomaly"
    assert bundle.items[0].source.anomaly_id == drop.id
    # The storm (as an event or as Kp readings) is among the first three facts.
    top = bundle.items[1:3]
    assert any(
        item.kind == "solar_condition"
        or (item.source.type == "anomaly" and item.source.anomaly_id == storm.id)
        for item in top
    )
    statistic = bundle.items[kinds.index("statistic")]
    assert _metric(statistic, "opening_strength") == pytest.approx(300 / 4000)
    assert "0.075 times the average of 4,000 per hour" in statistic.statement
    band = bundle.items[kinds.index("band_activity")]
    assert _metric(band, "observation_count") == 300
    assert band.confidence.level == "high"
    kp = next(
        item for item in bundle.items if item.observations.filters.observation_type == "kp_index"
    )
    assert _metric(kp, "kp_max") == 8.33
    # Nothing was missing, and 40m is outside the subject's scope.
    assert bundle.gaps == ()
    assert all(item.observations.filters.band in (None, "20m") for item in bundle.items)


def test_busy_hour_keeps_room_for_anomalies_and_the_sun(db_session: Session) -> None:
    """Fifty band and mode pairs on air: selection keeps the busiest and the context."""

    seed = Seed(db_session)
    hour = DAY + 15 * HOUR
    bands = ("160m", "80m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "6m")
    modes = ("FT8", "FT4", "CW", "WSPR", "JS8")
    counts: dict[tuple[str, str], int] = {}
    for band_index, band in enumerate(bands):
        for mode_index, mode in enumerate(modes):
            counts[(band, mode)] = 30_000 // (1 + band_index + 3 * mode_index)
            seed.band(hour, band, mode, counts[(band, mode)])
    seed.solar(hour - HOUR, "kp_index", 2.0)
    seed.solar(hour - 4 * HOUR, "solar_flux", 165.0)
    opening = seed.anomaly(
        hour,
        "band",
        "band=10m|mode=FT8",
        anomaly_type="propagation",
        score=0.81,
        actual=counts[("10m", "FT8")],
        expected=200,
        explanation="10m FT8 opened well beyond its usual level.",
    )
    seed.flush()

    subject = EvidenceSubject(type="window", start_time=hour, end_time=hour + HOUR)
    retrieval = EvidenceRetriever(db_session).retrieve(subject)
    bundle = build_bundle(retrieval, built_at=hour + 2 * HOUR)
    chosen = {item.id for item in bundle.items}

    assert len(retrieval.items) == 50 + 1 + 2
    assert len(bundle.items) == MAX_BUNDLE_ITEMS
    # The opening and both solar readings make it in despite the crowd.
    assert {"anomaly", "solar_condition"} <= {item.kind for item in bundle.items}
    assert sum(item.kind == "solar_condition" for item in bundle.items) == 2
    assert any(item.source.type == "anomaly" for item in bundle.items[:5])
    assert opening.id in {
        item.source.anomaly_id for item in bundle.items if item.source.type == "anomaly"
    }
    # The 13 band facts left out are the quietest.
    dropped = [entry.item for entry in rank(retrieval) if entry.item.id not in chosen]
    kept_counts = [
        _metric(item, "observation_count") for item in bundle.items if item.kind == "band_activity"
    ]
    assert len(dropped) == 13
    assert max(_metric(item, "observation_count") for item in dropped) <= min(kept_counts)


def test_aged_out_event_still_has_evidence(db_session: Session) -> None:
    """A week-old path: raw spots are gone, rollups and anomalies remain."""

    seed = Seed(db_session)
    then = DAY - timedelta(days=7) + 18 * HOUR
    seed.spot(DAY + HOUR)  # Raw storage now starts at DAY.
    seed.band(then, "20m", "FT8", 6000)
    seed.station(then, "DX1A", "sender", 340)
    seed.station(then, "K1ABC", "receiver", 95)
    seed.solar(then - HOUR, "kp_index", 3.0)
    seed.anomaly(
        then,
        "station",
        "callsign=K1ABC|direction=receiver",
        anomaly_type="station",
        severity="minor",
        score=0.55,
        actual=95,
        expected=40,
    )
    seed.flush()

    bundle = _bundle(
        db_session,
        EvidenceSubject(
            type="path",
            start_time=then,
            end_time=then + HOUR,
            sender="DX1A",
            receiver="K1ABC",
            band="20m",
        ),
    )
    kinds = {item.kind for item in bundle.items}

    assert {"station_activity", "band_activity", "anomaly", "solar_condition"} <= kinds
    assert all(
        not item.observations.retained for item in bundle.items if item.observations.kind == "spots"
    )
    assert any("aged out" in gap.reason for gap in bundle.gaps)
    station = next(
        item
        for item in bundle.items
        if item.kind == "station_activity" and item.observations.filters.callsign == "DX1A"
    )
    assert _metric(station, "observation_count") == 340
    # The stations are the subject, so their facts outrank the band's.
    assert kinds_order(bundle, "station_activity") < kinds_order(bundle, "band_activity")


def kinds_order(bundle: EvidenceBundle, kind: str) -> int:
    return next(index for index, item in enumerate(bundle.items) if item.kind == kind)


def test_sparse_data_lowers_confidence_and_rank(db_session: Session) -> None:
    """Two thin hours in a six-hour window, and an anomaly on a flat baseline."""

    seed = Seed(db_session)
    start = DAY + 2 * HOUR
    seed.band(start, "6m", "FT8", 12)
    seed.band(start + HOUR, "6m", "FT8", 30)
    flat = seed.anomaly(
        start,
        "band",
        "band=6m|mode=FT8",
        anomaly_type="propagation",
        severity="minor",
        score=0.6,
        actual=12,
        expected=0,
        baseline_quality="degenerate",
    )
    seed.flush()

    retrieval = EvidenceRetriever(db_session).retrieve(
        EvidenceSubject(type="window", start_time=start, end_time=start + 6 * HOUR, band="6m")
    )
    bundle = build_bundle(retrieval, built_at=start + 7 * HOUR)
    band = next(item for item in bundle.items if item.kind == "band_activity")
    event = next(item for item in bundle.items if item.kind == "anomaly")

    assert band.confidence.level == "low"
    assert band.confidence.coverage == pytest.approx(2 / 6)
    assert "42 observations" in band.confidence.reasons
    assert band.statement.startswith("6m FT8 had 42 reports from 1 sender to 1 receiver ")
    assert "data for 33% of the window" in band.confidence.reasons
    assert event.source.anomaly_id == flat.id  # type: ignore[union-attr]
    assert event.confidence.level == "low"
    assert "baseline has almost no spread" in event.confidence.reasons
    # No solar readings at all: both are reported as gaps.
    assert sorted(gap.reason for gap in bundle.gaps) == [
        "No kp_index readings from 2031-05-11 23:00 to 2031-05-12 08:00 UTC.",
        "No solar_flux readings from 2031-05-11 02:00 to 2031-05-12 08:00 UTC.",
    ]
    assert all(entry.reliability <= 0.4 for entry in rank(retrieval))


def test_long_window_without_daily_rollups(db_session: Session) -> None:
    """Three days with only hourly rollups (daily ones not yet built): gaps, no errors."""

    seed = Seed(db_session)
    seed.band(DAY + 5 * HOUR, "20m", "FT8", 4000)
    seed.flush()

    bundle = _bundle(
        db_session,
        EvidenceSubject(
            type="window",
            start_time=DAY,
            end_time=DAY + timedelta(days=3),
            band="20m",
            callsign="K1ABC",
        ),
    )

    assert bundle.items == ()
    assert {gap.kind for gap in bundle.gaps} == {
        "band_activity",
        "station_activity",
        "solar_condition",
    }
    assert any("2031-05-12 to 2031-05-14 UTC" in gap.reason for gap in bundle.gaps)
