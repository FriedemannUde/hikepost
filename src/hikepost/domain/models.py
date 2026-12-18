from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from hikepost.config import MAX_CAROUSEL_SLIDES


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PostState(StrEnum):
    DRAFT = "draft"
    RENDERED = "rendered"
    REVIEWED = "reviewed"
    APPROVED = "approved"
    PUBLISHED = "published"


MediaKind = Literal["image", "video"]


class SourceAsset(StrictModel):
    """A snapshot input file. For a video, `normalized_path` is the encoded slide video and
    `poster_path` a still frame of it."""

    asset_id: str
    media_kind: MediaKind = "image"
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
    duration_seconds: float | None = Field(default=None, gt=0)
    poster_path: str | None = None
    is_hdr: bool = False

    @property
    def is_video(self) -> bool:
        return self.media_kind == "video"

    @property
    def still_path(self) -> str:
        """A JPEG of the asset for previews."""
        return self.poster_path or self.normalized_path


class RouteFigures(StrictModel):
    """Totals the author sets in the hike's route.json, e.g. Komoot's, in place of those
    computed from the GPX track, whose elevation data can differ by a few metres."""

    distance_km: float | None = Field(default=None, gt=0, le=1000)
    ascent_m: float | None = Field(default=None, ge=0, le=20000)
    descent_m: float | None = Field(default=None, ge=0, le=20000)


class RouteSource(StrictModel):
    route_id: str
    original_name: str
    relative_path: str
    snapshot_path: str
    sha256: str
    figures: RouteFigures = Field(default_factory=RouteFigures)


class Evidence(StrictModel):
    evidence_id: str
    value: str
    source_asset_id: str
    source_kind: str
    confidence: str
    review_required: bool = False


class Slide(StrictModel):
    ordinal: int = Field(ge=1, le=MAX_CAROUSEL_SLIDES)
    asset_id: str
    role: str
    overlay_text: str | None = None
    alt_text: str
    # Strength of the colour look; route slides are never graded.
    look_strength: float = Field(default=1.0, ge=0, le=1.5)
    # Where the crop sits in a picture larger than the slide: 0 left/top, 1 right/bottom.
    crop_x: float = Field(default=0.5, ge=0, le=1)
    crop_y: float = Field(default=0.5, ge=0, le=1)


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
