"""A hike's photos and videos with the colour look, as source media for a reel editor.

Grading here rather than in the editor gives reel clips the same look as the carousel
slides. Files are full resolution, upright, and carry no metadata such as GPS.
"""

import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

from hikepost.media.images import srgb_image
from hikepost.media.look import apply_look, look_key, write_cube
from hikepost.media.video import H264_MASTER, grade_video, inspect_video
from hikepost.pipeline.create import SOURCE_IMAGE_TYPES, SOURCE_VIDEO_TYPES


class ReelMediaError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class GradedMedia:
    path: Path
    # An HDR source gets an SDR look and comes out with wrong colours.
    hdr_source: bool


def grade_reel_media(
    input_directory: Path, names: Sequence[str], strength: float, destination: Path
) -> list[GradedMedia]:
    """Grade the named input files into `destination`; a file graded before is kept."""
    sources = [_source(input_directory, name) for name in names]
    destination.mkdir(parents=True, exist_ok=True)
    graded: list[GradedMedia] = []
    for source in sources:
        is_video = source.suffix.lower() in SOURCE_VIDEO_TYPES
        target = destination / f"{source.stem}-{look_key(strength)}{'.mp4' if is_video else '.jpg'}"
        if not target.exists():
            # Written under a temporary name, so an interrupted run leaves no partial file.
            partial = target.with_name(f".partial-{target.name}")
            if is_video:
                _grade_video(source, partial, strength)
            else:
                _grade_photo(source, partial, strength)
            partial.replace(target)
        graded.append(GradedMedia(target, is_video and inspect_video(source).hdr))
    return graded


def _source(input_directory: Path, name: str) -> Path:
    path = input_directory / name
    if Path(name).name != name or path.is_symlink() or not path.is_file():
        raise ReelMediaError(f"Not a file in the input folder: {name}")
    if path.suffix.lower() not in SOURCE_IMAGE_TYPES | SOURCE_VIDEO_TYPES:
        raise ReelMediaError(f"Not a photo or video: {name}")
    return path


def _grade_photo(source: Path, destination: Path, strength: float) -> None:
    with Image.open(source) as image:
        upright = srgb_image(ImageOps.exif_transpose(image))
    apply_look(upright, strength).save(destination, format="JPEG", quality=95)
    destination.chmod(0o600)


def _grade_video(source: Path, destination: Path, strength: float) -> None:
    # ffmpeg's filter syntax cannot take the spaces of a hike folder name in a path.
    with tempfile.TemporaryDirectory() as directory:
        cube = Path(directory) / "look.cube"
        write_cube(strength, cube)
        grade_video(source, destination, cube, H264_MASTER)
