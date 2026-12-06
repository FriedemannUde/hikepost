from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PostState(StrEnum):
    DRAFT = "draft"
    RENDERED = "rendered"
    REVIEWED = "reviewed"
    APPROVED = "approved"
    PUBLISHED = "published"


class SourceAsset(StrictModel):
    asset_id: str
    original_name: str
    relative_path: str
    snapshot_path: str
    normalized_path: str
    sha256: str
    source_media_type: str
    normalized_media_type: str = "image/jpeg"
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    captured_at: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    is_route_screenshot: bool = False


class RouteSource(StrictModel):
    route_id: str
    original_name: str
    relative_path: str
    snapshot_path: str
    sha256: str


class Evidence(StrictModel):
    evidence_id: str
    value: str
    source_asset_id: str
    source_kind: str
    confidence: str
    review_required: bool = False


class Slide(StrictModel):
    ordinal: int = Field(ge=1, le=10)
    asset_id: str
    role: str
    overlay_text: str | None = None
    alt_text: str


class Publication(StrictModel):
    """Remote state of an Instagram export; saved before publishing to prevent double posts."""

    platform: str = "instagram"
    account: str
    container_id: str
    media_id: str | None = None
    permalink: str | None = None
    published_at: datetime | None = None


class PostPackage(StrictModel):
    schema_version: int = 1
    post_id: str
    title: str
    source_folder_name: str
    source_fingerprint: str
    created_at: datetime
    state: PostState = PostState.DRAFT
    assets: list[SourceAsset]
    route: RouteSource | None = None
    evidence: list[Evidence]
    caption: str
    slides: list[Slide]
    questions: list[str]
    publication: Publication | None = None


class InvalidPostTransitionError(Exception):
    pass


def transition_post(post: PostPackage, target: PostState) -> PostPackage:
    if post.state == target:
        return post
    allowed = {
        PostState.DRAFT: {PostState.RENDERED},
        PostState.RENDERED: {PostState.REVIEWED},
        PostState.REVIEWED: {PostState.APPROVED},
        PostState.APPROVED: {PostState.PUBLISHED},
        PostState.PUBLISHED: set(),
    }
    if target not in allowed[post.state]:
        raise InvalidPostTransitionError(f"Cannot transition {post.state} to {target}")
    return post.model_copy(update={"state": target})
