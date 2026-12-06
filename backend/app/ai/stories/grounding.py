"""Fact grounding for QSO Stories (Phase 4 Story 4.3).

Every number, time and date in a story must come from the evidence:

- ``observation`` and ``explanation``: from the items the section cites, or
  the event itself (its window and band).
- ``context``: from any item in the bundle, the event, or small whole
  numbers (0 to 10) used by general scales such as the Kp index's 0 to 9.

Band names (``20m``, ``70cm``) are names, not measurements, and are allowed
anywhere. Numbers inside words (``FT8``, ``G3``, callsigns) are skipped.
Signs are ignored ("fell by 11.4 dB" for -11.4). Rounding is not
allowed: the prompt forbids it, and "about 40,000" for 41,230 is exactly
the kind of drift these checks exist to catch.

The same matching tags each sentence with the evidence that supports it,
so every claim in a stored story can be traced to items, not just sections.
Numbers are the claims that can be checked without another model call;
whether a mechanism is "likely" is left to the prompt and evaluation (Epic 7).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from app.ai.evidence.models import Evidence, EvidenceBundle, EvidenceSubject
from app.ai.prompts.rendering import format_datetime, format_number
from app.ai.stories.models import SectionKind, StoryOutput, split_sentences

GENERAL_SCALE_LIMIT = 10

_DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
_TIME = re.compile(r"(?<![\d:])\d{1,2}:\d{2}(?![\d:])")
_BAND = re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s?c?m\b")
_NUMBER = re.compile(r"(?<![\w.,])[-+−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\w]|[.,]\d)")


@dataclass(frozen=True)
class Facts:
    """What a piece of text states: numbers, times and dates."""

    numbers: frozenset[Decimal] = frozenset()
    times: frozenset[str] = frozenset()
    dates: frozenset[str] = frozenset()

    def __or__(self, other: Facts) -> Facts:
        return Facts(
            self.numbers | other.numbers, self.times | other.times, self.dates | other.dates
        )

    def __bool__(self) -> bool:
        return bool(self.numbers or self.times or self.dates)

    def missing_from(self, known: Facts) -> list[str]:
        return sorted(
            [format_number(n) for n in self.numbers - known.numbers]
            + list(self.times - known.times)
            + list(self.dates - known.dates)
        )

    def overlaps(self, other: Facts) -> bool:
        return bool(
            self.numbers & other.numbers or self.times & other.times or self.dates & other.dates
        )


def _decimal(token: str) -> Decimal | None:
    try:
        return abs(Decimal(token.replace(",", "").replace("−", "-"))).normalize()
    except InvalidOperation:
        return None


def facts_in(text: str) -> Facts:
    dates = frozenset(_DATE.findall(text))
    text = _DATE.sub(" ", text)
    times = frozenset(time.zfill(5) for time in _TIME.findall(text))
    text = _TIME.sub(" ", text)
    text = _BAND.sub(" ", text)
    numbers = frozenset(
        value for value in map(_decimal, _NUMBER.findall(text)) if value is not None
    )
    return Facts(numbers, times, dates)


def _moment(value: str) -> Facts:
    # "2026-11-20T14:00:00Z" -> date 2026-11-20, time 14:00.
    date, _, clock = value.partition("T")
    return Facts(dates=frozenset({date}), times=frozenset({clock[:5]}))


def item_facts(item: Evidence) -> Facts:
    facts = facts_in(item.statement)
    for metric in item.metrics:
        for value in (metric.value, metric.expected):
            if isinstance(value, int | float) and not isinstance(value, bool):
                facts |= Facts(numbers=frozenset({abs(Decimal(format_number(value))).normalize()}))
    return (
        facts
        | _moment(format_datetime(item.window_start))
        | _moment(format_datetime(item.window_end))
    )


def subject_facts(subject: EvidenceSubject) -> Facts:
    return _moment(format_datetime(subject.start_time)) | _moment(format_datetime(subject.end_time))


def _union(facts: Iterable[Facts]) -> Facts:
    result = Facts()
    for each in facts:
        result |= each
    return result


@dataclass(frozen=True)
class TaggedSentence:
    text: str
    # 1-based evidence numbers supporting the sentence.
    citations: tuple[int, ...]


@dataclass
class Grounding:
    problems: list[str] = field(default_factory=list)
    sentences: dict[SectionKind, list[TaggedSentence]] = field(default_factory=dict)

    @property
    def grounded(self) -> bool:
        return not self.problems

    def sentence_citations(self) -> dict[SectionKind, list[tuple[str, tuple[int, ...]]]]:
        """For ``build_story``."""

        return {
            kind: [(sentence.text, sentence.citations) for sentence in sentences]
            for kind, sentences in self.sentences.items()
        }


def ground(output: StoryOutput, bundle: EvidenceBundle) -> Grounding:
    """Check every section's facts against its evidence, and tag its sentences.

    Assumes ``check_story`` passed, so every citation is in range.
    """

    per_item = [item_facts(item) for item in bundle.items]
    event = subject_facts(bundle.subject)
    everything = _union(per_item) | event
    result = Grounding()
    for section in output.sections:
        cited = sorted(set(section.citations))
        if section.kind == "context":
            known = everything
            scale = frozenset(Decimal(n) for n in range(GENERAL_SCALE_LIMIT + 1))
            known = known | Facts(numbers=scale)
            candidates = list(range(1, len(per_item) + 1))
        else:
            known = _union(per_item[n - 1] for n in cited) | event
            candidates = cited
        missing = facts_in(section.text).missing_from(known)
        if missing:
            result.problems.append(
                f"{section.kind}: {', '.join(missing)} not in the evidence it cites"
            )
        tagged = []
        for sentence in split_sentences(section.text):
            stated = facts_in(sentence)
            support = tuple(n for n in candidates if stated and stated.overlaps(per_item[n - 1]))
            tagged.append(TaggedSentence(sentence, support or tuple(cited)))
        result.sentences[section.kind] = tagged
    return result


REVISION_REQUEST = """\
Some facts in your story are not in the evidence the section cites:
{problems}

Rewrite the story. Use only numbers, times and dates that appear in the evidence, \
cite every item a section relies on, and keep the same JSON shape."""


def revision_request(grounding: Grounding) -> str:
    """The follow-up message asking the model to fix ungrounded facts."""

    return REVISION_REQUEST.format(
        problems="\n".join(f"- {problem}" for problem in grounding.problems)
    )
