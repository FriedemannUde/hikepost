import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from pydantic import Field, ValidationError

from hikepost.config import MAX_CAROUSEL_SLIDES
from hikepost.domain.models import PostPackage, PostState, Slide, SourceAsset, StrictModel
from hikepost.media.look import DEFAULT_LOOK_STRENGTH, MAX_LOOK_STRENGTH
from hikepost.pipeline.create import slide_role
from hikepost.pipeline.render import save_slide, slide_canvas
from hikepost.storage.posts import CAPTION_FILE, PostRepository

TIKTOK_DIRECTORY = "tiktok"
TIKTOK_MAX_HASHTAGS = 5
MAX_PLAN_BYTES = 50_000
HASHTAG_PATTERN = re.compile(r"(?<!\S)#\w+")


class ExportError(Exception):
    pass


class TikTokSlide(StrictModel):
    asset_id: str
    overlay_text: str | None = Field(default=None, max_length=120)
    look_strength: float = Field(default=DEFAULT_LOOK_STRENGTH, ge=0, le=MAX_LOOK_STRENGTH)
    crop_x: float = Field(default=0.5, ge=0, le=1)
    crop_y: float = Field(default=0.5, ge=0, le=1)


class TikTokPlan(StrictModel):
    """Optional TikTok selection, replacing the post's slides in the export."""

    slides: list[TikTokSlide] = Field(min_length=1, max_length=MAX_CAROUSEL_SLIDES)


@dataclass(frozen=True, slots=True)
class TikTokExport:
    folder: Path
    stills: list[str]
    """Files taken from a video; candidates for a real photo."""


def export_tiktok(post: PostPackage, repository: PostRepository) -> TikTokExport:
    """Render an approved post as photos plus caption, for manual upload in the app."""
    if post.state not in {PostState.APPROVED, PostState.PUBLISHED}:
        raise ExportError(f"Post is {post.state}; only approved posts can be exported")
    slides = _slides(post, repository)
    assets = {asset.asset_id: asset for asset in post.assets}
    export = TikTokExport(repository.directory / TIKTOK_DIRECTORY, [])
    target = export.folder
    with tempfile.TemporaryDirectory(dir=repository.directory, prefix=".tiktok-") as temporary:
        staging = Path(temporary) / TIKTOK_DIRECTORY
        staging.mkdir(mode=0o700)
        for slide in slides:
            asset = assets.get(slide.asset_id)
            name = _file_name(slide, asset)
            if asset is not None and asset.is_video:
                export.stills.append(name)
            canvas = slide_canvas(post, repository.directory, slide)
            save_slide(canvas, staging / name)
        caption = staging / CAPTION_FILE
        caption.write_text(_tiktok_caption(post.caption) + "\n", encoding="utf-8")
        caption.chmod(0o600)
        if target.exists():
            shutil.rmtree(target)
        staging.rename(target)
    return export


def _file_name(slide: Slide, asset: SourceAsset | None) -> str:
    suffix = "-standbild" if asset is not None and asset.is_video else ""
    return f"{slide.ordinal:02d}{suffix}.jpg"


def _slides(post: PostPackage, repository: PostRepository) -> list[Slide]:
    """The export's slides in order."""
    plan = _load_plan(repository.tiktok_plan_path)
    if plan is None:
        return [
            slide.model_copy(update={"ordinal": ordinal})
            for ordinal, slide in enumerate(_photo_slides(post), start=1)
        ]
    return [
        Slide(
            ordinal=ordinal,
            role=_role(post, planned.asset_id),
            alt_text="",
            **planned.model_dump(),
        )
        for ordinal, planned in enumerate(plan.slides, start=1)
    ]


def _load_plan(path: Path) -> TikTokPlan | None:
    if not path.is_file():
        return None
    if path.stat().st_size > MAX_PLAN_BYTES:
        raise ExportError(f"{path.name} is too large")
    try:
        return TikTokPlan.model_validate_json(path.read_text(encoding="utf-8"))
    except (ValidationError, UnicodeDecodeError) as error:
        raise ExportError(f"Invalid {path.name}: {error}") from error


def _role(post: PostPackage, asset_id: str) -> str:
    if post.route is not None and asset_id == post.route.route_id:
        return "route"
    asset = next((asset for asset in post.assets if asset.asset_id == asset_id), None)
    if asset is None:
        raise ExportError(f"Unknown asset in the TikTok plan: {asset_id}")
    return slide_role(asset)


def _photo_slides(post: PostPackage) -> list[Slide]:
    """Slides in order, without route videos where the GPX route slide already shows the tour."""
    slides = sorted(post.slides, key=lambda slide: slide.ordinal)
    if post.route is None or all(slide.asset_id != post.route.route_id for slide in slides):
        return slides
    redundant = {
        asset.asset_id for asset in post.assets if asset.is_video and asset.is_route_screenshot
    }
    return [slide for slide in slides if slide.asset_id not in redundant]


def _tiktok_caption(caption: str) -> str:
    """Keep only the first hashtags; TikTok rejects more."""
    surplus = list(HASHTAG_PATTERN.finditer(caption))[TIKTOK_MAX_HASHTAGS:]
    for match in reversed(surplus):
        caption = caption[: match.start()].rstrip(" ") + caption[match.end() :]
    return caption.rstrip()
