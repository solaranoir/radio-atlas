import uuid
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from app.ai.evidence.models import (
    EVIDENCE_ID_PATTERN,
    MAX_BUNDLE_ITEMS,
    Evidence,
    EvidenceBundle,
    EvidenceSubject,
    ObservationLink,
)

START = datetime(2026, 11, 20, 14, tzinfo=UTC)
END = START + timedelta(hours=1)
ANOMALY_ID = uuid.UUID("6f1c0a52-8d3e-5b7a-9c41-2e8f0d6b3a17")


def band_evidence(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "kind": "band_activity",
        "statement": "20m FT8 had 41,230 reports from 1,812 senders, 14:00-15:00 UTC.",
        "window_start": START,
        "window_end": END,
        "metrics": [
            {"name": "observation_count", "value": 41230, "expected": 28900.0},
            {"name": "unique_sender_count", "value": 1812},
            {"name": "snr_avg_db", "value": -11.4, "unit": "dB"},
        ],
        "source": {
            "type": "rollup",
            "table": "analytics_band_hourly",
            "bucket_start": START,
            "bucket_end": END,
        },
        "observations": {
            "kind": "spots",
            "start_time": START,
            "end_time": END,
            "filters": {"band": "20m", "mode": "FT8"},
            "retained": True,
        },
        "confidence": {"level": "high", "sample_count": 41230, "coverage": 1.0},
    }
    data.update(overrides)
    return data


def solar_evidence() -> dict[str, Any]:
    return {
        "kind": "solar_condition",
        "statement": "Kp reached 7 (G3 storm) at 14:40 UTC.",
        "window_start": START,
        "window_end": END,
        "metrics": [{"name": "kp_max", "value": 7.0}],
        "source": {"type": "observations"},
        "observations": {
            "kind": "solar_conditions",
            "start_time": START,
            "end_time": END,
            "filters": {"observation_type": "kp_index"},
            "retained": True,
        },
        "confidence": {"level": "high", "sample_count": 2},
    }


def bundle(items: list[dict[str, Any]], **overrides: Any) -> EvidenceBundle:
    data: dict[str, Any] = {
        "subject": {
            "type": "anomaly",
            "start_time": START,
            "end_time": END,
            "anomaly_id": ANOMALY_ID,
            "band": "20m",
            "mode": "FT8",
        },
        "items": items,
        "builder_version": "evidence-builder-1",
        "built_at": END + timedelta(minutes=5),
    }
    data.update(overrides)
    return EvidenceBundle.model_validate(data)


def test_ids_are_derived_from_what_the_fact_is_about() -> None:
    first = Evidence.model_validate(band_evidence())
    recounted = Evidence.model_validate(
        band_evidence(
            statement="20m FT8 had 41,300 reports.",
            metrics=[{"name": "observation_count", "value": 41300}],
        )
    )
    other_band = Evidence.model_validate(
        band_evidence(observations={**band_evidence()["observations"], "filters": {"band": "15m"}})
    )

    assert EVIDENCE_ID_PATTERN.fullmatch(first.id)
    # Late data changes the values, not what the fact is about.
    assert recounted.id == first.id
    assert other_band.id != first.id


def test_aging_out_does_not_change_an_id() -> None:
    retained = Evidence.model_validate(band_evidence())
    aged = Evidence.model_validate(
        band_evidence(observations={**band_evidence()["observations"], "retained": False})
    )

    assert aged.id == retained.id


def test_a_stored_id_round_trips_and_a_wrong_one_is_rejected() -> None:
    evidence = Evidence.model_validate(band_evidence())

    assert Evidence.model_validate_json(evidence.model_dump_json()) == evidence
    with pytest.raises(ValidationError, match="does not match"):
        Evidence.model_validate(band_evidence(id="ev_0000000000000000"))


def test_tier_follows_the_source() -> None:
    rollup = Evidence.model_validate(band_evidence())
    anomaly = Evidence.model_validate(
        band_evidence(
            kind="anomaly",
            source={"type": "anomaly", "anomaly_id": ANOMALY_ID, "detector_version": "d1"},
        )
    )

    assert rollup.tier == "observed"
    assert anomaly.tier == "modeled"


def test_timestamps_must_be_aware_and_are_normalized_to_utc() -> None:
    pacific = timezone(timedelta(hours=-8))
    evidence = Evidence.model_validate(
        band_evidence(window_start=START.astimezone(pacific), window_end=END.astimezone(pacific))
    )

    assert evidence.window_start == START and evidence.window_start.tzinfo == UTC
    with pytest.raises(ValidationError, match="timezone-aware"):
        Evidence.model_validate(band_evidence(window_start=START.replace(tzinfo=None)))


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"window_end": START}, "window_start must be before"),
        ({"window_end": END + timedelta(hours=1)}, "must cover the evidence window"),
        ({"metrics": []}, "at least 1"),
        ({"metrics": [{"name": "n", "value": 1}, {"name": "n", "value": 2}]}, "unique"),
        ({"metrics": [{"name": "Observation Count", "value": 1}]}, "snake_case"),
        ({"statement": ""}, "at least 1"),
        ({"source": {"type": "forecast"}}, "does not match any of the expected tags"),
        ({"surprise": True}, "Extra inputs"),
    ],
)
def test_invalid_evidence_is_rejected(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Evidence.model_validate(band_evidence(**overrides))


@pytest.mark.parametrize(
    ("link", "message"),
    [
        (
            {"kind": "solar_conditions", "filters": {"band": "20m"}},
            "observation_type only",
        ),
        (
            {"kind": "spots", "filters": {"observation_type": "kp_index"}},
            "cannot filter on observation_type",
        ),
        ({"kind": "spots", "filters": {"callsign": "K1ABC"}}, "go together"),
        ({"kind": "spots", "end_time": START}, "before end_time"),
    ],
)
def test_invalid_observation_links_are_rejected(link: dict[str, Any], message: str) -> None:
    data = {"start_time": START, "end_time": END, "retained": True, **link}
    with pytest.raises(ValidationError, match=message):
        ObservationLink.model_validate(data)


def test_station_links_need_a_direction() -> None:
    link = ObservationLink.model_validate(
        {
            "kind": "spots",
            "start_time": START,
            "end_time": END,
            "filters": {"callsign": "K1ABC", "direction": "receiver"},
            "retained": False,
        }
    )

    assert link.identity() == {
        "kind": "spots",
        "start_time": "2026-11-20T14:00:00Z",
        "end_time": "2026-11-20T15:00:00Z",
        "filters": {"callsign": "K1ABC", "direction": "receiver"},
    }


@pytest.mark.parametrize(
    ("subject", "message"),
    [
        ({"type": "anomaly"}, "anomaly_id is required"),
        ({"type": "window", "anomaly_id": ANOMALY_ID}, "only for, anomaly"),
        ({"type": "path", "sender": "K1ABC"}, "sender and a receiver"),
    ],
)
def test_subjects_need_their_identifiers(subject: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        EvidenceSubject.model_validate({"start_time": START, "end_time": END, **subject})


def test_bundle_resolves_citations() -> None:
    result = bundle([band_evidence(), solar_evidence()])
    band, solar = result.items

    assert result.get(solar.id) is solar
    assert result.get(band.id).kind == "band_activity"
    with pytest.raises(KeyError):
        result.get("ev_ffffffffffffffff")


def test_bundle_rejects_duplicate_facts_and_oversized_bundles() -> None:
    with pytest.raises(ValidationError, match="unique"):
        bundle([band_evidence(), band_evidence(statement="Same fact, restated.")])

    too_many = [
        band_evidence(
            observations={
                **band_evidence()["observations"],
                "filters": {"band": "20m", "mode": f"M{index}"},
            }
        )
        for index in range(MAX_BUNDLE_ITEMS + 1)
    ]
    with pytest.raises(ValidationError, match=f"at most {MAX_BUNDLE_ITEMS}"):
        bundle(too_many)


def test_fingerprint_changes_only_when_the_facts_change() -> None:
    original = bundle([band_evidence(), solar_evidence()])
    rebuilt_later = bundle(
        [
            band_evidence(observations={**band_evidence()["observations"], "retained": False}),
            solar_evidence(),
        ],
        built_at=END + timedelta(days=5),
    )
    recounted = bundle(
        [
            band_evidence(metrics=[{"name": "observation_count", "value": 41300}]),
            solar_evidence(),
        ]
    )
    reordered = bundle([solar_evidence(), band_evidence()])
    new_builder = bundle([band_evidence(), solar_evidence()], builder_version="evidence-builder-2")

    assert rebuilt_later.fingerprint() == original.fingerprint()
    assert recounted.fingerprint() != original.fingerprint()
    # Order is the ranking, which a story depends on.
    assert reordered.fingerprint() != original.fingerprint()
    assert new_builder.fingerprint() != original.fingerprint()


def test_bundle_round_trips_through_json() -> None:
    original = bundle(
        [band_evidence(), solar_evidence()],
        gaps=[{"kind": "station_activity", "reason": "No station rollups for this hour."}],
    )

    restored = EvidenceBundle.model_validate_json(original.model_dump_json())

    assert restored == original
    assert restored.fingerprint() == original.fingerprint()
