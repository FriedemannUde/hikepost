import re
from pathlib import Path

from pydantic import ValidationError

from hikepost.ai.contracts import (
    CreativeBrief,
    CreativeProposal,
    InvalidCreativeProposalError,
    build_creative_brief,
    validate_creative_proposal,
)
from hikepost.config import LANGUAGE
from hikepost.domain.models import PostPackage, PostState, Slide, transition_post
from hikepost.media.images import write_preview
from hikepost.media.look import DEFAULT_LOOK_STRENGTH
from hikepost.media.video import VideoError, write_video_preview
from hikepost.pipeline.create import review_questions, slide_role
from hikepost.pipeline.render import render_post
from hikepost.storage.posts import PostRepository

PREVIEW_MAX_SIDE = 1024
MAX_PROPOSAL_BYTES = 200_000
# Public text must not contain measured or priced values that no evidence supports.
QUANTITY_PATTERN = re.compile(r"(\d[\d.,]*)\s*(km|hm|m|h|std|min|€|eur)(?!\w)", re.IGNORECASE)
UNIT_ALIASES = {"hm": "m", "std": "h", "eur": "€"}


def prepare_creative_brief(
    post: PostPackage, repository: PostRepository, brand_profile: str
) -> CreativeBrief:
    preview_paths: dict[str, str] = {}
    for asset in post.assets:
        relative = Path("assets/preview") / f"{asset.asset_id}.jpg"
        if asset.is_video and asset.duration_seconds:
            try:
                write_video_preview(
                    repository.directory / asset.normalized_path,
                    repository.directory / relative,
                    asset.duration_seconds,
                    PREVIEW_MAX_SIDE,
                )
            except VideoError:
                continue
        else:
            write_preview(
                repository.directory / asset.still_path,
                repository.directory / relative,
                PREVIEW_MAX_SIDE,
            )
        preview_paths[asset.asset_id] = relative.as_posix()
    if post.route is not None:
        route_slide = next(
            (slide for slide in post.slides if slide.asset_id == post.route.route_id), None
        )
        if route_slide is not None:
            preview_paths[post.route.route_id] = f"rendered/{route_slide.ordinal:02d}.jpg"
    return build_creative_brief(post, LANGUAGE, brand_profile, preview_paths)


def load_proposal(path: Path) -> CreativeProposal:
    if not path.is_file():
        raise InvalidCreativeProposalError(f"No proposal at {path}")
    if path.stat().st_size > MAX_PROPOSAL_BYTES:
        raise InvalidCreativeProposalError("Proposal file is too large")
    try:
        return CreativeProposal.model_validate_json(path.read_text(encoding="utf-8"))
    except (ValidationError, UnicodeDecodeError) as error:
        raise InvalidCreativeProposalError(f"Invalid proposal: {error}") from error


def apply_proposal(
    post: PostPackage, proposal: CreativeProposal, repository: PostRepository
) -> PostPackage:
    validate_creative_proposal(post, proposal)
    slides = [
        Slide(
            ordinal=ordinal,
            asset_id=slide.asset_id,
            role=_role(post, slide.asset_id),
            overlay_text=slide.overlay_text,
            alt_text=slide.alt_text,
            look_strength=(
                DEFAULT_LOOK_STRENGTH if slide.look_strength is None else slide.look_strength
            ),
            crop_x=slide.crop_x,
            crop_y=slide.crop_y,
        )
        for ordinal, slide in enumerate(proposal.slides, start=1)
    ]
    questions = [
        *review_questions(post.assets, post.route),
        *proposal.questions,
        *_unsupported_quantity_questions(post, proposal),
    ]
    updated = transition_post(post, PostState.RENDERED).model_copy(
        update={
            "caption": proposal.full_caption,
            "slides": slides,
            "questions": list(dict.fromkeys(questions)),
        }
    )
    render_post(updated, repository.directory)
    repository.save(updated)
    repository.save_caption(proposal.full_caption)
    return updated


def _role(post: PostPackage, asset_id: str) -> str:
    if post.route is not None and asset_id == post.route.route_id:
        return "route"
    return slide_role(next(asset for asset in post.assets if asset.asset_id == asset_id))


def _unsupported_quantity_questions(post: PostPackage, proposal: CreativeProposal) -> list[str]:
    supported = {
        _quantity_key(match)
        for evidence in post.evidence
        for match in QUANTITY_PATTERN.finditer(evidence.value)
    }
    public_texts = [
        proposal.caption,
        *(slide.overlay_text or "" for slide in proposal.slides),
        *(slide.alt_text for slide in proposal.slides),
    ]
    unsupported = [
        match.group(0)
        for text in public_texts
        for match in QUANTITY_PATTERN.finditer(text)
        if _quantity_key(match) not in supported
    ]
    return [
        f"Wert ohne Beleg in Notizen oder Routendaten: „{value}“ – bitte prüfen."
        for value in dict.fromkeys(unsupported)
    ]


def _quantity_key(match: re.Match[str]) -> tuple[str, str]:
    digits = re.sub(r"[.,]", "", match.group(1).rstrip(".,"))
    unit = match.group(2).casefold()
    return digits.lstrip("0") or "0", UNIT_ALIASES.get(unit, unit)
