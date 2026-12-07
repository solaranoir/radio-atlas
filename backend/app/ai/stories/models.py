"""The QSO Story contract (Phase 4 Story 4.1). See docs/architecture/QSO_Story_Contract.md.

Three layers:

- ``StoryOutput``: exactly what the model returns (the ``qso_story`` output
  schema), with citations as the evidence numbers shown in the prompt.
- ``check_story``: the structure rules a JSON Schema can't express. Every
  problem is listed, so a rejected story can be logged in full.
- ``QSOStory``: the stored story. Citations are resolved to evidence ids,
  and it carries its evidence bundle and how it was made, so every sentence
  can be traced to evidence and every story to its prompt (ADR-004).
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.ai.evidence.models import EvidenceBundle, EvidenceSubject
from app.ai.providers.contracts import CompletionResponse

SectionKind = Literal["observation", "explanation", "context"]
Confidence = Literal["high", "medium", "low"]

# The order sections appear in, and are required in.
SECTION_ORDER: tuple[SectionKind, ...] = ("observation", "explanation", "context")
# Sections that must cite at least one item, when there is evidence to cite.
# The explanation is also exempt when the model says the evidence isn't
# enough: it then says what is missing.
CITATION_REQUIRED: frozenset[SectionKind] = frozenset({"observation", "explanation"})

# The prompt asks for less (12 words, 1-3 sentences). Checks are looser so a
# near miss isn't paid for twice: they catch answers that are clearly wrong.
MAX_HEADLINE_WORDS = 16
MAX_HEADLINE_CHARACTERS = 120
MAX_SECTION_SENTENCES = 4
MAX_SECTION_CHARACTERS = 700
MAX_LIMITATIONS_CHARACTERS = 300

CONFIDENCE_RANK: dict[Confidence, int] = {"low": 0, "medium": 1, "high": 2}

STORY_SCHEMA_VERSION = "1"

# A sentence ends at . ! or ? followed by space and a capital, digit or quote.
# Decimals (14.074) and times (14:00) don't end sentences.
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# What the model returns.


class OutputSection(_Frozen):
    kind: SectionKind
    text: str
    citations: tuple[int, ...]


class StoryOutput(_Frozen):
    headline: str
    sections: tuple[OutputSection, ...]
    confidence: Confidence
    enough_evidence: bool
    limitations: str

    @classmethod
    def parse(cls, text: str) -> StoryOutput:
        """The model's JSON; ``StoryContractError`` if it doesn't fit the schema."""

        try:
            return cls.model_validate_json(text)
        except ValidationError as error:
            problems = [
                f"{'.'.join(map(str, item['loc'])) or 'story'}: {item['msg']}"
                for item in error.errors()
            ]
            raise StoryContractError(problems) from error


class StoryContractError(ValueError):
    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = tuple(problems)


def split_sentences(text: str) -> list[str]:
    stripped = text.strip()
    return _SENTENCE_BREAK.split(stripped) if stripped else []


def sentence_count(text: str) -> int:
    return len(split_sentences(text))


def check_story(output: StoryOutput, bundle: EvidenceBundle) -> list[str]:
    """Every way ``output`` breaks the contract for this bundle; empty if none."""

    problems: list[str] = []
    headline = output.headline.strip()
    if not headline:
        problems.append("headline is empty")
    elif len(headline.split()) > MAX_HEADLINE_WORDS or len(headline) > MAX_HEADLINE_CHARACTERS:
        problems.append(
            f"headline is longer than {MAX_HEADLINE_WORDS} words or "
            f"{MAX_HEADLINE_CHARACTERS} characters"
        )

    kinds = tuple(section.kind for section in output.sections)
    if kinds != SECTION_ORDER:
        problems.append(f"sections must be {', '.join(SECTION_ORDER)} in order, got {kinds}")

    count = len(bundle.items)
    cited_levels: list[int] = []
    for section in output.sections:
        name = f"{section.kind} section"
        sentences = sentence_count(section.text)
        if sentences == 0:
            problems.append(f"{name} is empty")
        elif sentences > MAX_SECTION_SENTENCES or len(section.text) > MAX_SECTION_CHARACTERS:
            problems.append(
                f"{name} is longer than {MAX_SECTION_SENTENCES} sentences or "
                f"{MAX_SECTION_CHARACTERS} characters"
            )
        unknown = sorted({n for n in section.citations if not 1 <= n <= count})
        if unknown:
            problems.append(
                f"{name} cites {', '.join(map(str, unknown))}, but the evidence is "
                f"numbered 1 to {count}"
                if count
                else f"{name} cites {', '.join(map(str, unknown))}, but there is no evidence"
            )
        exempt = not count or (section.kind == "explanation" and not output.enough_evidence)
        if section.kind in CITATION_REQUIRED and not section.citations and not exempt:
            problems.append(f"{name} cites no evidence")
        cited_levels += [
            CONFIDENCE_RANK[bundle.items[n - 1].confidence.level]
            for n in section.citations
            if 1 <= n <= count
        ]

    if not output.enough_evidence and output.confidence != "low":
        problems.append("confidence must be low when the evidence is not enough")
    if not bundle.items and output.enough_evidence:
        problems.append("enough_evidence must be false when there is no evidence")
    if cited_levels and CONFIDENCE_RANK[output.confidence] > max(cited_levels):
        problems.append(f"confidence {output.confidence} is higher than any evidence it cites")
    if len(output.limitations) > MAX_LIMITATIONS_CHARACTERS:
        problems.append(f"limitations are longer than {MAX_LIMITATIONS_CHARACTERS} characters")
    return problems


def story_check(bundle: EvidenceBundle) -> Callable[[CompletionResponse], str | None]:
    """An output check for ``GuardedModel.complete``: rejects answers that break the contract."""

    def check(response: CompletionResponse) -> str | None:
        try:
            output = StoryOutput.parse(response.text)
        except StoryContractError as error:
            return f"story doesn't match its schema: {error}"
        problems = check_story(output, bundle)
        return f"story breaks its contract: {'; '.join(problems)}" if problems else None

    check.__name__ = "story_contract"  # How logs name it.
    return check


# The stored story.


class StorySentence(_Frozen):
    """One sentence and the evidence that supports it (Story 4.3 grounding)."""

    text: str = Field(min_length=1)
    citations: tuple[str, ...]


class StorySection(_Frozen):
    kind: SectionKind
    text: str = Field(min_length=1)
    # Evidence ids, in the order first cited; each is in the story's bundle.
    citations: tuple[str, ...]
    # The text split into sentences, each tagged with its supporting evidence.
    sentences: tuple[StorySentence, ...] = ()


class StoryProvenance(_Frozen):
    """How a story was made: enough to reproduce its prompt and explain its cost."""

    template: str = Field(pattern=r"^[a-z][a-z0-9_]*@[1-9][0-9]*$")
    template_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    bundle_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    provider: str
    model: str
    request_id: str | None
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    generated_at: datetime

    @field_validator("generated_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("generated_at must be timezone-aware")
        return value

    @property
    def cache_key(self) -> str:
        """Same prompt, same evidence, same model: the same story can be served."""

        return cache_key(self.template_hash, self.bundle_fingerprint, self.model)


def cache_key(template_hash: str, bundle_fingerprint: str, model: str) -> str:
    payload = json.dumps([STORY_SCHEMA_VERSION, template_hash, bundle_fingerprint, model])
    return hashlib.sha256(payload.encode()).hexdigest()


class QSOStory(_Frozen):
    schema_version: str = STORY_SCHEMA_VERSION
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    subject: EvidenceSubject
    headline: str = Field(min_length=1)
    sections: tuple[StorySection, ...]
    confidence: Confidence
    enough_evidence: bool
    limitations: str
    evidence: EvidenceBundle
    provenance: StoryProvenance

    @field_validator("sections")
    @classmethod
    def _order(cls, sections: tuple[StorySection, ...]) -> tuple[StorySection, ...]:
        if tuple(section.kind for section in sections) != SECTION_ORDER:
            raise ValueError(f"sections must be {', '.join(SECTION_ORDER)} in order")
        return sections

    def cited(self) -> list[str]:
        """Every evidence id the story cites, in order of first citation."""

        return list(dict.fromkeys(i for section in self.sections for i in section.citations))

    def section(self, kind: SectionKind) -> StorySection:
        return next(section for section in self.sections if section.kind == kind)


def build_story(
    output: StoryOutput,
    bundle: EvidenceBundle,
    *,
    evidence_ids: Sequence[str],
    provenance: StoryProvenance,
    sentence_citations: Mapping[SectionKind, Sequence[tuple[str, Sequence[int]]]] | None = None,
) -> QSOStory:
    """The stored story; ``StoryContractError`` if ``output`` breaks the contract.

    ``evidence_ids`` is ``RenderedPrompt.evidence_ids``: citation ``n`` is
    ``evidence_ids[n - 1]``. It must match the bundle, so a story is never
    resolved against different evidence than it was shown.
    ``sentence_citations`` tags each section's sentences with the evidence
    numbers supporting them (from grounding).
    """

    if tuple(evidence_ids) != tuple(item.id for item in bundle.items):
        raise StoryContractError(["the prompt's evidence does not match the bundle"])
    if provenance.bundle_fingerprint != bundle.fingerprint():
        raise StoryContractError(["the provenance fingerprint does not match the bundle"])
    problems = check_story(output, bundle)
    if problems:
        raise StoryContractError(problems)
    sections = tuple(
        StorySection(
            kind=section.kind,
            text=section.text.strip(),
            citations=tuple(dict.fromkeys(evidence_ids[n - 1] for n in section.citations)),
            sentences=tuple(
                StorySentence(
                    text=text,
                    citations=tuple(dict.fromkeys(evidence_ids[n - 1] for n in numbers)),
                )
                for text, numbers in (sentence_citations or {}).get(section.kind, ())
            ),
        )
        for section in output.sections
    )
    return QSOStory(
        subject=bundle.subject,
        headline=output.headline.strip(),
        sections=sections,
        confidence=output.confidence,
        enough_evidence=output.enough_evidence,
        limitations=output.limitations.strip(),
        evidence=bundle,
        provenance=provenance,
    )
