"""The QSO Story contract (Story 4.1)."""

import json
import uuid
from datetime import UTC, datetime
from typing import Any, get_args

import pytest
from pydantic import ValidationError

from app.ai.evidence.models import EvidenceBundle
from app.ai.prompts.library import PromptLibrary
from app.ai.providers.contracts import CompletionResponse, TokenUsage
from app.ai.stories.models import (
    SECTION_ORDER,
    QSOStory,
    SectionKind,
    StoryContractError,
    StoryOutput,
    StoryProvenance,
    build_story,
    cache_key,
    check_story,
    sentence_count,
    story_check,
)
from tests.unit.ai.evidence.test_evidence_models import band_evidence, bundle, solar_evidence


def evidence(**confidence: str) -> EvidenceBundle:
    band = band_evidence()
    if "band" in confidence:
        band["confidence"] = {**band["confidence"], "level": confidence["band"]}
    return bundle([band, solar_evidence()])


def output(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "headline": "A geomagnetic storm reshaped 20m FT8 activity",
        "sections": [
            {
                "kind": "observation",
                "text": "20m FT8 had 41,230 reports, well above the usual 28,900.",
                "citations": [1],
            },
            {
                "kind": "explanation",
                "text": "Kp reached 7 at 14:40 UTC. A storm this strong likely changed paths.",
                "citations": [2, 1, 2],
            },
            {
                "kind": "context",
                "text": "The Kp index measures geomagnetic disturbance.",
                "citations": [],
            },
        ],
        "confidence": "high",
        "enough_evidence": True,
        "limitations": "The evidence does not show which paths changed.",
    }
    data.update(overrides)
    return data


def parsed(**overrides: Any) -> StoryOutput:
    return StoryOutput.parse(json.dumps(output(**overrides)))


def provenance(bundle_: EvidenceBundle, **overrides: Any) -> StoryProvenance:
    data: dict[str, Any] = {
        "template": "qso_story@1",
        "template_hash": "a" * 64,
        "bundle_fingerprint": bundle_.fingerprint(),
        "provider": "anthropic",
        "model": "claude-haiku-5-5",
        "request_id": "req_1",
        "input_tokens": 3000,
        "output_tokens": 400,
        "generated_at": datetime(2026, 12, 6, 15, tzinfo=UTC),
    }
    data.update(overrides)
    return StoryProvenance.model_validate(data)


def story(bundle_: EvidenceBundle | None = None, **overrides: Any) -> QSOStory:
    bundle_ = bundle_ or evidence()
    return build_story(
        parsed(**overrides),
        bundle_,
        evidence_ids=[item.id for item in bundle_.items],
        provenance=provenance(bundle_),
    )


# The model's output matches the template that asks for it.


def test_story_output_matches_the_qso_story_schema() -> None:
    schema = PromptLibrary.load().for_purpose("qso_story").output.json_schema
    assert schema is not None

    assert set(schema["properties"]) == set(StoryOutput.model_fields)
    section = schema["properties"]["sections"]["items"]
    assert set(section["properties"]) == {"kind", "text", "citations"}
    assert section["properties"]["kind"]["enum"] == list(get_args(SectionKind))
    assert list(SECTION_ORDER) == list(get_args(SectionKind))
    assert schema["properties"]["confidence"]["enum"] == ["high", "medium", "low"]


def test_extra_or_missing_fields_are_schema_problems() -> None:
    with pytest.raises(StoryContractError) as raised:
        StoryOutput.parse(json.dumps({**output(), "mood": "upbeat", "headline": None}))

    problems = raised.value.problems
    assert any(problem.startswith("headline:") for problem in problems)
    assert any(problem.startswith("mood:") for problem in problems)


def test_invalid_json_is_a_schema_problem() -> None:
    with pytest.raises(StoryContractError, match="Invalid JSON"):
        StoryOutput.parse('{"headline": ')


# Building the stored story.


def test_a_good_story_resolves_citations_to_evidence_ids() -> None:
    bundle_ = evidence()
    built = story(bundle_)

    first, second = (item.id for item in bundle_.items)
    assert [section.kind for section in built.sections] == list(SECTION_ORDER)
    assert built.section("observation").citations == (first,)
    # Duplicates removed, order of first citation kept.
    assert built.section("explanation").citations == (second, first)
    assert built.section("context").citations == ()
    assert built.cited() == [first, second]
    assert built.subject == bundle_.subject
    assert built.evidence == bundle_
    assert isinstance(built.id, uuid.UUID)


def test_a_story_round_trips_through_json() -> None:
    built = story()

    assert QSOStory.model_validate_json(built.model_dump_json()) == built


def test_whitespace_is_trimmed() -> None:
    built = story(headline="  Storm on 20m \n", limitations=" None. ")

    assert built.headline == "Storm on 20m"
    assert built.limitations == "None."


def test_a_story_is_resolved_only_against_the_evidence_it_was_shown() -> None:
    bundle_ = evidence()

    with pytest.raises(StoryContractError, match="does not match the bundle"):
        build_story(
            parsed(),
            bundle_,
            evidence_ids=[item.id for item in reversed(bundle_.items)],
            provenance=provenance(bundle_),
        )
    with pytest.raises(StoryContractError, match="fingerprint does not match"):
        build_story(
            parsed(),
            bundle_,
            evidence_ids=[item.id for item in bundle_.items],
            provenance=provenance(bundle_, bundle_fingerprint="b" * 64),
        )


# The structure rules.


def sections(*specs: tuple[str, str, list[int]]) -> list[dict[str, Any]]:
    return [{"kind": kind, "text": text, "citations": cites} for kind, text, cites in specs]


OK = "One sentence."


@pytest.mark.parametrize(
    ("overrides", "problem"),
    [
        ({"headline": " "}, "headline is empty"),
        ({"headline": "word " * 17}, "headline is longer than 16 words"),
        (
            {"sections": sections(("observation", OK, [1]), ("context", OK, []))},
            "sections must be observation, explanation, context in order",
        ),
        (
            {
                "sections": sections(
                    ("explanation", OK, [1]), ("observation", OK, [1]), ("context", OK, [])
                )
            },
            "in order",
        ),
        (
            {
                "sections": sections(
                    ("observation", "", [1]), ("explanation", OK, [1]), ("context", OK, [])
                )
            },
            "observation section is empty",
        ),
        (
            {
                "sections": sections(
                    ("observation", "A. B. C. D. E.", [1]),
                    ("explanation", OK, [1]),
                    ("context", OK, []),
                )
            },
            "observation section is longer than 4 sentences",
        ),
        (
            {
                "sections": sections(
                    ("observation", OK, [1]), ("explanation", OK, [3, 0]), ("context", OK, [])
                )
            },
            "explanation section cites 0, 3, but the evidence is numbered 1 to 2",
        ),
        (
            {
                "sections": sections(
                    ("observation", OK, []), ("explanation", OK, [2]), ("context", OK, [])
                )
            },
            "observation section cites no evidence",
        ),
        (
            {
                "sections": sections(
                    ("observation", OK, [1]), ("explanation", OK, []), ("context", OK, [])
                )
            },
            "explanation section cites no evidence",
        ),
        ({"enough_evidence": False}, "confidence must be low when the evidence is not enough"),
        ({"limitations": "x" * 301}, "limitations are longer than 300 characters"),
    ],
)
def test_contract_problems(overrides: dict[str, Any], problem: str) -> None:
    problems = check_story(parsed(**overrides), evidence())

    assert any(problem in found for found in problems), problems


def test_confidence_cant_exceed_the_cited_evidence() -> None:
    weak = evidence(band="low")
    claims = parsed(
        sections=sections(("observation", OK, [1]), ("explanation", OK, [1]), ("context", OK, []))
    )

    assert check_story(claims, weak) == ["confidence high is higher than any evidence it cites"]
    assert check_story(claims.model_copy(update={"confidence": "low"}), weak) == []


def test_insufficient_evidence_may_leave_the_explanation_uncited() -> None:
    thin = parsed(
        sections=sections(
            ("observation", OK, [1]),
            ("explanation", "The evidence does not show a cause.", []),
            ("context", OK, []),
        ),
        enough_evidence=False,
        confidence="low",
    )

    assert check_story(thin, evidence()) == []


def test_an_empty_bundle_needs_no_citations() -> None:
    nothing = parsed(
        sections=sections(
            ("observation", "No reports were found.", []),
            ("explanation", "The evidence cannot explain it.", []),
            ("context", OK, []),
        ),
        enough_evidence=False,
        confidence="low",
    )

    assert check_story(nothing, bundle([])) == []


def test_an_empty_bundle_can_only_say_so() -> None:
    empty = bundle([])
    claims = parsed(
        sections=sections(
            ("observation", "Nothing was measured.", [1]),
            ("explanation", OK, []),
            ("context", OK, []),
        )
    )

    problems = check_story(claims, empty)

    assert "observation section cites 1, but there is no evidence" in problems
    assert "enough_evidence must be false when there is no evidence" in problems


def test_every_problem_is_reported_at_once() -> None:
    problems = check_story(parsed(headline="", enough_evidence=False), evidence())

    assert len(problems) == 2


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("", 0),
        ("Signals on 14.074 MHz peaked at 14:00 UTC.", 1),
        ("The band opened. It closed at 16:00 UTC.", 2),
        ("Kp reached 7! Was it a storm? Likely. 20m faded.", 4),
        ("Ends without a full stop", 1),
    ],
)
def test_sentence_count(text: str, count: int) -> None:
    assert sentence_count(text) == count


# Use in the guard, provenance and storage.


def response(text: str) -> CompletionResponse:
    return CompletionResponse(
        text=text,
        model="claude-haiku-5-5",
        provider="anthropic",
        stop_reason="end_turn",
        usage=TokenUsage(input_tokens=1, output_tokens=1),
        request_id=None,
        latency_ms=1,
    )


def test_story_check_works_as_a_guard_check() -> None:
    check = story_check(evidence())

    assert check(response(json.dumps(output()))) is None
    rejected = check(response(json.dumps(output(headline=""))))
    assert rejected == "story breaks its contract: headline is empty"
    malformed = check(response("not json"))
    assert malformed is not None and malformed.startswith("story doesn't match its schema")


def test_the_cache_key_follows_prompt_evidence_and_model() -> None:
    bundle_ = evidence()
    base = provenance(bundle_)

    assert base.cache_key == cache_key("a" * 64, bundle_.fingerprint(), "claude-haiku-5-5")
    assert provenance(bundle_, request_id="other", output_tokens=9).cache_key == base.cache_key
    assert provenance(bundle_, model="claude-sonnet-5-5").cache_key != base.cache_key
    assert provenance(bundle_, template_hash="b" * 64).cache_key != base.cache_key


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"template": "qso_story"}, "should match pattern"),
        ({"template_hash": "abc"}, "should match pattern"),
        ({"generated_at": datetime(2026, 12, 6, 15)}, "timezone-aware"),
        ({"input_tokens": -1}, "greater than or equal to 0"),
    ],
)
def test_invalid_provenance(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        provenance(evidence(), **overrides)


def test_stored_stories_keep_their_section_order() -> None:
    data = json.loads(story().model_dump_json())
    data["sections"].reverse()

    with pytest.raises(ValidationError, match="in order"):
        QSOStory.model_validate(data)
