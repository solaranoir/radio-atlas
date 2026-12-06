"""QSO Stories end to end on seeded scenarios (Phase 4 Story 4.5).

Everything is real except the model: the evidence engine reads seeded
rollups, anomalies and solar readings from Postgres, the shipped prompt is
rendered, the guard runs, and stories are stored. The model is scripted (no
cost, ADR-011): each answer is written against the evidence numbers in the
prompt it receives, the way a real model would cite them. Running these
scenarios against Claude is deferred to the evaluation run, #239.

The scenarios reuse the evidence engine's (tests/integration/analytics/
test_evidence_scenarios.py), so a story is checked against evidence whose
numbers are known.
"""

import json
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.ai.evidence.models import EvidenceBundle, EvidenceSubject
from app.ai.evidence.ranking import build_bundle
from app.ai.evidence.retrieval import EvidenceRetriever
from app.ai.guard.budget import MemorySpendLedger
from app.ai.guard.guard import GuardedModel
from app.ai.prompts.library import PromptLibrary
from app.ai.providers.contracts import CompletionRequest
from app.ai.providers.mock import MockLLMProvider
from app.ai.stories.models import QSOStory
from app.ai.stories.repository import DatabaseStoryRepository
from app.ai.stories.service import QSOStoryService, StoryResult
from app.ai.stories.subjects import subject_for_anomaly, subject_key
from app.infrastructure.database.models import AnomalyEvent
from tests.integration.analytics.test_evidence_scenarios import DAY, HOUR, Seed

pytestmark = pytest.mark.integration

Shown = dict[int, str]
Write = Callable[[Shown], dict[str, Any]]


def shown(request: CompletionRequest) -> Shown:
    """The evidence in the first prompt: citation number to statement."""

    return {
        int(number): statement
        for number, statement in re.findall(
            r'^(?:<data name="evidence">)?\[(\d+)\] (.+)$',
            request.messages[0].content,
            re.MULTILINE,
        )
    }


def find(evidence: Shown, *words: str) -> int:
    """The number of the first item whose statement has all ``words``."""

    return next(n for n, text in evidence.items() if all(word in text for word in words))


def answer(
    observation: tuple[str, list[int]],
    explanation: tuple[str, list[int]],
    context: tuple[str, list[int]],
    *,
    headline: str = "A severe geomagnetic storm silenced 20m FT8",
    confidence: str = "high",
    enough_evidence: bool = True,
    limitations: str = "The evidence does not show which paths were lost.",
) -> dict[str, Any]:
    sections = zip(
        ("observation", "explanation", "context"), (observation, explanation, context), strict=True
    )
    return {
        "headline": headline,
        "sections": [
            {"kind": kind, "text": text, "citations": citations}
            for kind, (text, citations) in sections
        ],
        "confidence": confidence,
        "enough_evidence": enough_evidence,
        "limitations": limitations,
    }


class Writer:
    """A scripted model: each answer is written from the evidence it is shown."""

    def __init__(self, *writes: Write) -> None:
        self.writes = list(writes)

    def __call__(self, request: CompletionRequest) -> str:
        return json.dumps(self.writes.pop(0)(shown(request)))


class Scenario:
    def __init__(self, session: Session, writer: Writer, now: datetime) -> None:
        self.provider = MockLLMProvider(responder=writer)
        self.repository = DatabaseStoryRepository(lambda: Session(bind=session.connection()))
        self.service = QSOStoryService(
            model=GuardedModel(self.provider, MemorySpendLedger()),
            prompts=PromptLibrary.load(),
            repository=self.repository,
            build_bundle=lambda subject, built_at: build_bundle(
                EvidenceRetriever(session).retrieve(subject), built_at=built_at
            ),
            now=lambda: now,
        )

    async def story(self, subject: EvidenceSubject) -> StoryResult:
        return await self.service.story_for(subject, visitor="visitor-1")


def item(story: QSOStory | EvidenceBundle, *words: str) -> str:
    evidence = story.evidence if isinstance(story, QSOStory) else story
    return next(i.id for i in evidence.items if all(word in i.statement for word in words))


# Scenarios


BLACKOUT = DAY + 10 * HOUR
AFTER = BLACKOUT + 4 * HOUR  # The hour's rollups are final.


def storm(seed: Seed) -> AnomalyEvent:
    """A G4 storm wipes out 20m FT8 (as in the evidence engine's scenario)."""

    for hour in range(1, 25):
        seed.band(BLACKOUT - hour * HOUR, "20m", "FT8", 4000)
    seed.band(BLACKOUT, "20m", "FT8", 300, snr=-19.5)
    seed.solar(BLACKOUT - HOUR, "kp_index", 7.67)
    seed.solar(BLACKOUT + timedelta(minutes=30), "kp_index", 8.33)
    seed.solar(BLACKOUT - 6 * HOUR, "solar_flux", 182.0)
    drop = seed.anomaly(
        BLACKOUT,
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
    seed.flush()
    return drop


def quiet_drop(seed: Seed) -> AnomalyEvent:
    """20m FT8 drops just as far, but the Sun and the field are quiet."""

    for hour in range(1, 25):
        seed.band(BLACKOUT - hour * HOUR, "20m", "FT8", 4000)
    seed.band(BLACKOUT, "20m", "FT8", 300)
    seed.solar(BLACKOUT + timedelta(minutes=30), "kp_index", 2.0)
    seed.solar(BLACKOUT - 6 * HOUR, "solar_flux", 182.0)
    drop = seed.anomaly(
        BLACKOUT,
        "band",
        "band=20m|mode=FT8",
        anomaly_type="propagation",
        score=0.88,
        direction="low",
        actual=300,
        expected=4000,
        explanation="20m FT8 reports fell far below the usual level.",
    )
    seed.flush()
    return drop


def storm_story(evidence: Shown) -> dict[str, Any]:
    """A grounded story of the storm."""

    return answer(
        (
            "20m FT8 had 300 reports from 15 senders between 10:00 and 11:00 UTC. "
            "That was 0.075 times the usual 4,000 per hour.",
            [find(evidence, "15 senders"), find(evidence, "0.075 times")],
        ),
        (
            "Kp reached 8.33 at 10:30 UTC, a severe geomagnetic storm. "
            "A storm this strong likely absorbed most 20m signals.",
            [find(evidence, "Kp was 8.33"), find(evidence, "anomaly")],
        ),
        ("Solar flux was 182 SFU earlier that day. Kp runs from 0 to 9.", []),
    )


# Tests


async def test_the_storm_story_end_to_end(db_session: Session) -> None:
    drop = storm(Seed(db_session))
    scenario = Scenario(db_session, Writer(storm_story), AFTER)
    subject = subject_for_anomaly(drop)

    result = await scenario.story(subject)

    assert result.status == "generated"
    story = result.story
    assert story is not None
    assert len(scenario.provider.requests) == 1  # Grounded first time: no revision.
    assert story.subject.anomaly_id == drop.id
    anomaly = next(i for i in story.evidence.items if i.source.type == "anomaly")
    assert anomaly.source.anomaly_id == drop.id  # type: ignore[union-attr]
    assert story.section("explanation").citations == (item(story, "Kp was 8.33"), anomaly.id)

    # Each sentence traces to the items holding its numbers.
    observation = story.section("observation").sentences
    assert [s.text for s in observation] == [
        "20m FT8 had 300 reports from 15 senders between 10:00 and 11:00 UTC.",
        "That was 0.075 times the usual 4,000 per hour.",
    ]
    assert observation[1].citations == (item(story, "0.075 times"),)
    assert item(story, "Kp was 8.33") in story.section("explanation").sentences[0].citations
    # Context may draw on evidence it doesn't cite; the tag still finds it.
    assert story.section("context").sentences[0].citations == (item(story, "Solar flux"),)

    # Stored with its evidence, and served from storage after that.
    assert await scenario.repository.get(story.id) == story
    again = await scenario.story(subject)
    assert again.status == "cached" and again.story == story
    assert len(scenario.provider.requests) == 1


async def test_drifted_and_misattributed_numbers_are_revised(db_session: Session) -> None:
    drop = storm(Seed(db_session))

    def drifted(evidence: Shown) -> dict[str, Any]:
        return answer(
            (
                "20m FT8 fell to about 250 reports, a tenth of the usual 4,000.",
                [find(evidence, "0.075 times")],
            ),
            # The Kp reading is real, but this section cites only the flux.
            ("Kp reached 8.33 during a geomagnetic storm.", [find(evidence, "Solar flux")]),
            ("Geomagnetic storms can close the high bands.", []),
        )

    scenario = Scenario(db_session, Writer(drifted, storm_story), AFTER)

    result = await scenario.story(subject_for_anomaly(drop))

    assert result.status == "generated"
    first, revision = scenario.provider.requests
    problems = revision.messages[-1].content
    assert "observation: 250 not in the evidence it cites" in problems
    assert "explanation: 8.33 not in the evidence it cites" in problems
    assert "4000" not in problems  # 4,000 is in the cited statistic.
    assert revision.messages[0] == first.messages[0]
    assert result.story is not None and "300 reports" in result.story.section("observation").text


async def test_a_story_still_ungrounded_is_not_stored(db_session: Session) -> None:
    drop = storm(Seed(db_session))

    def invented(evidence: Shown) -> dict[str, Any]:
        return answer(
            ("20m FT8 lost 3,700 reports in an hour.", [find(evidence, "0.075 times")]),
            ("Kp reached 8.33 during the storm.", [find(evidence, "Kp was 8.33")]),
            ("Such storms happen a few times each cycle.", []),
        )

    scenario = Scenario(db_session, Writer(invented, invented), AFTER)
    subject = subject_for_anomaly(drop)

    result = await scenario.story(subject)

    assert (result.status, result.reason) == ("unavailable", "ungrounded")
    assert result.evidence is not None and len(result.evidence.items) == 5
    assert await scenario.repository.latest_any(subject_key(subject)) is None


async def test_evidence_that_contradicts_a_storm(db_session: Session) -> None:
    """The model reaches for a storm the quiet Kp doesn't support, then says so."""

    drop = quiet_drop(Seed(db_session))

    def assumed_storm(evidence: Shown) -> dict[str, Any]:
        return answer(
            ("20m FT8 had 300 reports, far below normal.", [find(evidence, "0.075 times")]),
            ("Kp reached 8, a severe storm.", [find(evidence, "Kp was")]),
            ("Storms like this close 20m.", []),
        )

    def honest(evidence: Shown) -> dict[str, Any]:
        return answer(
            (
                "20m FT8 had 300 reports between 10:00 and 11:00 UTC, 0.075 times the usual 4,000.",
                [find(evidence, "0.075 times")],
            ),
            (
                "The evidence does not explain the drop. Kp was 2 at 10:30 UTC, "
                "so a geomagnetic storm is unlikely.",
                [find(evidence, "Kp was 2")],
            ),
            ("Drops like this can also follow local noise or fewer stations on air.", []),
            headline="20m FT8 went quiet without a storm",
            confidence="low",
            enough_evidence=False,
            limitations="Nothing in the evidence explains why reports fell.",
        )

    scenario = Scenario(db_session, Writer(assumed_storm, honest), AFTER)

    result = await scenario.story(subject_for_anomaly(drop))

    assert "explanation: 8 not in the evidence it cites" in (
        scenario.provider.requests[1].messages[-1].content
    )
    story = result.story
    assert result.status == "generated" and story is not None
    assert (story.confidence, story.enough_evidence) == ("low", False)
    assert story.section("explanation").citations == (item(story, "Kp was 2"),)


async def test_thin_evidence_cannot_be_told_with_high_confidence(db_session: Session) -> None:
    """Two thin hours of 6m, a flat baseline, no solar data: low confidence only."""

    seed = Seed(db_session)
    start = DAY + 2 * HOUR
    seed.band(start, "6m", "FT8", 12)
    seed.band(start + HOUR, "6m", "FT8", 30)
    seed.anomaly(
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
    subject = EvidenceSubject(type="window", start_time=start, end_time=start + 6 * HOUR, band="6m")

    def told(confidence: str, enough: bool) -> Write:
        def write(evidence: Shown) -> dict[str, Any]:
            return answer(
                ("6m FT8 had 42 reports in the window.", [find(evidence, "42 reports")]),
                (
                    "A sporadic-E opening is possible, but the evidence is too thin to say.",
                    [find(evidence, "anomaly")] if enough else [],
                ),
                ("6m openings are often brief.", []),
                headline="A brief, thinly recorded 6m opening",
                confidence=confidence,
                enough_evidence=enough,
                limitations="No solar data was found for the window.",
            )

        return write

    scenario = Scenario(
        db_session, Writer(told("high", True), told("low", False)), start + 12 * HOUR
    )

    overclaimed = await scenario.story(subject)
    honest = await scenario.story(subject)

    # The prompt showed what was missing.
    assert "Not found:\n- solar_condition: No kp_index readings" in (
        scenario.provider.requests[0].messages[0].content
    )
    assert (overclaimed.status, overclaimed.reason) == ("unavailable", "output_rejected")
    assert overclaimed.evidence is not None and overclaimed.evidence.gaps
    assert honest.status == "generated" and honest.story is not None
    assert honest.story.confidence == "low"
