"""Fact grounding (Story 4.3)."""

from decimal import Decimal

import pytest

from app.ai.prompts.rendering import format_number
from app.ai.stories.grounding import facts_in, ground, revision_request
from tests.unit.ai.stories.test_story_contract import evidence, parsed, sections

OK_CONTEXT: tuple[str, str, list[int]] = (
    "context",
    "The Kp index measures geomagnetic disturbance.",
    [],
)


def numbers(text: str) -> set[str]:
    return {format_number(n) for n in facts_in(text).numbers}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("41,230 reports from 1,812 senders", {"41230", "1812"}),
        ("SNR averaged -11.4 dB, or −11.4", {"11.4"}),
        ("Kp reached 7 (G3 storm)", {"7"}),
        ("FT8 on 20m and 70cm; JA1ABC heard G4XYZ", set()),
        ("about 0.5 of normal.", {"0.5"}),
        ("14.074 MHz", {"14.074"}),
        ("It rose 43%.", {"43"}),
        ("Ends with a number 12.", {"12"}),
    ],
)
def test_numbers_found_in_text(text: str, expected: set[str]) -> None:
    assert numbers(text) == expected


def test_times_and_dates_are_their_own_facts() -> None:
    facts = facts_in("From 2026-11-20 14:00 to 9:30 UTC, between 14:00-15:00.")

    assert facts.dates == {"2026-11-20"}
    assert facts.times == {"14:00", "09:30", "15:00"}
    assert facts.numbers == frozenset()


def test_a_story_from_the_evidence_is_grounded_and_tagged() -> None:
    bundle_ = evidence()

    result = ground(parsed(), bundle_)

    assert result.grounded, result.problems
    observation = result.sentences["observation"]
    assert [s.citations for s in observation] == [(1,)]
    first, second = result.sentences["explanation"]
    assert first.text == "Kp reached 7 at 14:40 UTC."
    assert first.citations == (2,)
    # No facts to match: the section's citations.
    assert second.citations == (1, 2)


@pytest.mark.parametrize(
    ("observation", "missing"),
    [
        ("20m FT8 had about 40,000 reports.", "40000"),
        ("20m FT8 had 41,230 reports at 16:30 UTC.", "16:30"),
        ("20m FT8 had 41,230 reports on 2026-11-21.", "2026-11-21"),
        ("Signals averaged -12 dB.", "12"),
    ],
)
def test_facts_not_in_the_cited_evidence_are_problems(observation: str, missing: str) -> None:
    story = parsed(
        sections=sections(
            ("observation", observation, [1]), ("explanation", "Kp reached 7.", [2]), OK_CONTEXT
        )
    )

    result = ground(story, evidence())

    assert not result.grounded
    assert result.problems == [f"observation: {missing} not in the evidence it cites"]


def test_facts_must_come_from_the_items_the_section_cites() -> None:
    # Kp 7 is in item 2, but the explanation only cites item 1.
    story = parsed(
        sections=sections(
            ("observation", "41,230 reports.", [1]),
            ("explanation", "Kp reached 7.", [1]),
            OK_CONTEXT,
        )
    )

    assert ground(story, evidence()).problems == ["explanation: 7 not in the evidence it cites"]


@pytest.mark.parametrize(
    ("context", "grounded"),
    [
        ("The Kp index runs from 0 to 9.", True),
        ("Busy hours here can pass 41,230 reports.", True),
        ("Storms above Kp 12 are rare.", False),
        ("Typical counts are 50,000.", False),
    ],
)
def test_context_may_use_any_evidence_and_small_scale_numbers(context: str, grounded: bool) -> None:
    story = parsed(
        sections=sections(
            ("observation", "41,230 reports.", [1]),
            ("explanation", "Kp reached 7.", [2]),
            ("context", context, []),
        )
    )

    assert ground(story, evidence()).grounded is grounded


def test_the_event_window_is_always_allowed() -> None:
    story = parsed(
        sections=sections(
            ("observation", "Between 14:00 and 15:00 UTC on 2026-11-20, 41,230 reports.", [1]),
            ("explanation", "Kp reached 7.", [2]),
            OK_CONTEXT,
        )
    )

    assert ground(story, evidence()).grounded


def test_metric_values_count_as_evidence() -> None:
    # 28,900 appears only as the metric's expected value, not in the statement.
    story = parsed(
        sections=sections(
            ("observation", "Usually 28,900 reports; this hour 1,812 senders.", [1]),
            ("explanation", "Kp reached 7.", [2]),
            OK_CONTEXT,
        )
    )

    assert ground(story, evidence()).grounded


def test_the_revision_request_lists_the_problems() -> None:
    story = parsed(
        sections=sections(
            ("observation", "About 40,000 reports.", [1]),
            ("explanation", "Kp hit 8.", [2]),
            OK_CONTEXT,
        )
    )

    text = revision_request(ground(story, evidence()))

    assert "- observation: 40000 not in the evidence it cites" in text
    assert "- explanation: 8 not in the evidence it cites" in text
    assert "same JSON shape" in text


def test_numbers_are_compared_as_values() -> None:
    assert facts_in("7.0 and 7").numbers == {Decimal(7)}
