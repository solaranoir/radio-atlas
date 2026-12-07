"""The QSO Story API (Phase 4 Story 4.4). See docs/api/QSO_Story_API.md."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from app.ai.evaluation.review import FlagCategory, ReviewError, ReviewQueue
from app.ai.evidence.models import (
    Evidence,
    EvidenceBundle,
    EvidenceGap,
    EvidenceKind,
    EvidenceSubject,
)
from app.ai.evidence.retrieval import SubjectNotFoundError
from app.ai.stories.models import Confidence, QSOStory, SectionKind
from app.ai.stories.service import QSOStoryService, StoryResult, StoryStatus, get_story_service
from app.ai.stories.subjects import subject_for_anomaly
from app.api.dependencies import get_db
from app.api.errors import APIError
from app.api.visitors import VisitorSaltMissingError, visitor_id
from app.config import Settings, get_settings
from app.repositories.anomalies import get_anomaly

router = APIRouter(prefix="/qso-stories", tags=["qso-stories"])

MAX_WINDOW = timedelta(days=7)

ExpandParam = Annotated[
    Literal["evidence"] | None,
    Query(description="`evidence` adds each item's metrics, source and observations link."),
]


def _error(code: str, message: str, description: str, status: int) -> dict[int | str, Any]:
    return {
        status: {
            "description": description,
            "content": {
                "application/json": {"example": {"error": {"code": code, "message": message}}}
            },
        }
    }


_DISABLED = _error(
    "qso_stories_unavailable", "QSO Stories are not available", "Stories are switched off", 503
)


# Requests


class StorySubject(BaseModel):
    """An explicit event: a time window (optionally one band, mode or station), or a path."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["window", "path"]
    start_time: datetime
    end_time: datetime
    band: str | None = Field(default=None, max_length=16)
    mode: str | None = Field(default=None, max_length=16)
    callsign: str | None = Field(default=None, max_length=32)
    sender: str | None = Field(default=None, max_length=32)
    receiver: str | None = Field(default=None, max_length=32)

    @field_validator("start_time", "end_time")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("times must include a timezone")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _window(self) -> StorySubject:
        if self.start_time >= self.end_time:
            raise ValueError("start_time must be before end_time")
        if self.end_time - self.start_time > MAX_WINDOW:
            raise ValueError("the window can be at most 7 days")
        if self.end_time > datetime.now(UTC):
            raise ValueError("the window must have ended")
        return self


class CreateStoryRequest(BaseModel):
    """Exactly one of ``anomaly_id`` or ``subject``."""

    model_config = ConfigDict(extra="forbid")

    anomaly_id: uuid.UUID | None = None
    subject: StorySubject | None = None
    # Ask for a new story even if one is stored; limited per event.
    regenerate: bool = False

    @model_validator(mode="after")
    def _one_subject(self) -> CreateStoryRequest:
        if (self.anomaly_id is None) == (self.subject is None):
            raise ValueError("give exactly one of anomaly_id or subject")
        return self


# Responses


class EvidenceItemResponse(BaseModel):
    id: str
    kind: EvidenceKind
    statement: str
    confidence: Confidence
    # With ?expand=evidence: metrics, source, observations link and window.
    detail: Evidence | None = None


class SentenceResponse(BaseModel):
    text: str
    citations: list[str]


class SectionResponse(BaseModel):
    kind: SectionKind
    text: str
    citations: list[str]
    sentences: list[SentenceResponse]


class StoryResponse(BaseModel):
    id: uuid.UUID
    subject: EvidenceSubject
    headline: str
    sections: list[SectionResponse]
    confidence: Confidence
    enough_evidence: bool
    limitations: str
    template: str
    model: str
    generated_at: datetime
    evidence: list[EvidenceItemResponse]
    gaps: list[EvidenceGap]


class StoryResultResponse(BaseModel):
    status: StoryStatus
    story: StoryResponse | None = None
    # For status "unavailable": the evidence to show without a story.
    evidence: list[EvidenceItemResponse] | None = None
    gaps: list[EvidenceGap] | None = None
    reason: str | None = None
    message: str | None = None
    retry_after_seconds: int | None = None


def _items(bundle: EvidenceBundle, expand: bool) -> list[EvidenceItemResponse]:
    return [
        EvidenceItemResponse(
            id=item.id,
            kind=item.kind,
            statement=item.statement,
            confidence=item.confidence.level,
            detail=item if expand else None,
        )
        for item in bundle.items
    ]


def story_response(story: QSOStory, *, expand: bool) -> StoryResponse:
    return StoryResponse(
        id=story.id,
        subject=story.subject,
        headline=story.headline,
        sections=[
            SectionResponse(
                kind=section.kind,
                text=section.text,
                citations=list(section.citations),
                sentences=[
                    SentenceResponse(text=sentence.text, citations=list(sentence.citations))
                    for sentence in section.sentences
                ],
            )
            for section in story.sections
        ],
        confidence=story.confidence,
        enough_evidence=story.enough_evidence,
        limitations=story.limitations,
        template=story.provenance.template,
        model=story.provenance.model,
        generated_at=story.provenance.generated_at,
        evidence=_items(story.evidence, expand),
        gaps=list(story.evidence.gaps),
    )


def result_response(result: StoryResult, *, expand: bool) -> StoryResultResponse:
    return StoryResultResponse(
        status=result.status,
        story=story_response(result.story, expand=expand) if result.story else None,
        evidence=_items(result.evidence, expand) if result.evidence else None,
        gaps=list(result.evidence.gaps) if result.evidence else None,
        reason=result.reason,
        message=result.message,
        retry_after_seconds=(
            math.ceil(result.retry_after_seconds)
            if result.retry_after_seconds is not None
            else None
        ),
    )


# Dependencies


def enabled_settings() -> Settings:
    settings = get_settings()
    if not settings.radio_atlas_qso_stories_enabled:
        raise APIError(503, "qso_stories_unavailable", "QSO Stories are not available")
    return settings


def qso_story_service() -> QSOStoryService:
    return get_story_service()


# Endpoints


@router.post(
    "",
    response_model=StoryResultResponse,
    responses={
        **_error("anomaly_not_found", "Anomaly not found", "Anomaly not found", 404),
        **_DISABLED,
    },
)
async def create_story(
    body: CreateStoryRequest,
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(enabled_settings)],
    service: Annotated[QSOStoryService, Depends(qso_story_service)],
    session: Annotated[Session, Depends(get_db)],
    expand: ExpandParam = None,
) -> StoryResultResponse:
    """The story for an event: stored, newly generated, or the evidence on its own.

    Always 200 with a ``status`` unless the anomaly doesn't exist. When no new
    story could be had, ``reason`` and ``message`` say why; a ``Retry-After``
    header is set when waiting would help.
    """

    try:
        visitor = visitor_id(request, settings)
    except VisitorSaltMissingError:
        raise APIError(503, "qso_stories_unavailable", "QSO Stories are not available") from None

    if body.anomaly_id is not None:
        event = get_anomaly(session, body.anomaly_id)
        if event is None:
            raise APIError(404, "anomaly_not_found", "Anomaly not found")
        subject = subject_for_anomaly(event)
    else:
        assert body.subject is not None
        subject = EvidenceSubject.model_validate(body.subject.model_dump())
    session.close()  # Story generation uses its own sessions; don't hold this one.

    try:
        result = await service.story_for(subject, visitor=visitor, regenerate=body.regenerate)
    except SubjectNotFoundError:
        raise APIError(404, "anomaly_not_found", "Anomaly not found") from None
    payload = result_response(result, expand=expand == "evidence")
    if payload.retry_after_seconds is not None:
        response.headers["Retry-After"] = str(payload.retry_after_seconds)
    return payload


class FlagRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: FlagCategory
    comment: Annotated[str | None, Field(max_length=500)] = None


class FlagResponse(BaseModel):
    received: bool
    message: str


@router.post(
    "/{story_id}/flags",
    response_model=FlagResponse,
    status_code=202,
    responses={
        **_error("qso_story_not_found", "QSO Story not found", "Story not found", 404),
        **_DISABLED,
    },
)
def flag_story(
    story_id: Annotated[uuid.UUID, Path()],
    body: FlagRequest,
    request: Request,
    settings: Annotated[Settings, Depends(enabled_settings)],
    session: Annotated[Session, Depends(get_db)],
) -> FlagResponse:
    """Flag a story as wrong, unclear, not useful or offensive, for human review.

    One flag per visitor per story counts; flagging again is accepted and
    ignored. Visitors are identified only by the salted hash used for rate
    limits.
    """

    try:
        visitor = visitor_id(request, settings)
    except VisitorSaltMissingError:
        raise APIError(503, "qso_stories_unavailable", "QSO Stories are not available") from None
    comment = body.comment.strip() if body.comment else None
    try:
        ReviewQueue(session).flag(
            story_id, visitor=visitor, category=body.category, comment=comment or None
        )
    except ReviewError:
        raise APIError(404, "qso_story_not_found", "QSO Story not found") from None
    session.commit()
    return FlagResponse(received=True, message="Thanks. Someone will review this story.")


@router.get(
    "/{story_id}",
    response_model=StoryResponse,
    responses={
        **_error("qso_story_not_found", "QSO Story not found", "Story not found", 404),
        **_DISABLED,
    },
)
async def get_story(
    story_id: Annotated[uuid.UUID, Path()],
    _: Annotated[Settings, Depends(enabled_settings)],
    service: Annotated[QSOStoryService, Depends(qso_story_service)],
    expand: ExpandParam = None,
) -> StoryResponse:
    """A stored story by id. Reading a story never calls the model."""

    story = await service.get(story_id)
    if story is None:
        raise APIError(404, "qso_story_not_found", "QSO Story not found")
    return story_response(story, expand=expand == "evidence")
