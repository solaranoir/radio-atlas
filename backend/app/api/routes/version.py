"""Build version metadata endpoint for post-deploy verification (Story 3.2, #203)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.config import Settings, get_settings
from app.deployment.versioning import resolve_build_info

version_router = APIRouter(tags=["health"])


class BuildVersionResponse(BaseModel):
    app_version: str
    artifact_version: str
    git_sha: str
    short_sha: str
    build_time: str
    environment: str
    service: str


@version_router.get("/version", response_model=BuildVersionResponse)
def get_version(
    settings: Annotated[Settings, Depends(get_settings)],
) -> BuildVersionResponse:
    """Return immutable build version and deployed commit metadata."""

    info = resolve_build_info(settings)
    return BuildVersionResponse(**info.as_dict())
