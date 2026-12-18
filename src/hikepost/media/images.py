import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageCms, ImageOps
from pillow_heif import register_heif_opener

MAX_IMAGE_PIXELS = 100_000_000
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
register_heif_opener()
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))


@dataclass(frozen=True, slots=True)
class ImageDetails:
    width: int
    height: int
    captured_at: str | None
    latitude: float | None
    longitude: float | None


def inspect_image(path: Path) -> ImageDetails:
    with Image.open(path) as image:
        image.verify()
    with Image.open(path) as image:
        transposed = ImageOps.exif_transpose(image)
        captured_at = _captured_at(image)
        latitude, longitude = _coordinates(image)
        return ImageDetails(
            width=transposed.width,
            height=transposed.height,
            captured_at=captured_at,
            latitude=latitude,
            longitude=longitude,
        )


def normalize_image(source: Path, destination: Path) -> None:
    with Image.open(source) as image:
        transposed = ImageOps.exif_transpose(image)
        normalized = srgb_image(transposed)
        destination.parent.mkdir(parents=True, exist_ok=True)
        normalized.save(destination, format="JPEG", quality=92, optimize=True)
    destination.chmod(0o600)


def write_preview(source: Path, destination: Path, max_side: int) -> None:
    with Image.open(source) as image:
        preview = srgb_image(image)
    preview.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    destination.parent.mkdir(parents=True, exist_ok=True)
    preview.save(destination, format="JPEG", quality=85, optimize=True)
    destination.chmod(0o600)


def _captured_at(image: Image.Image) -> str | None:
    value = image.getexif().get(36867)
    return str(value) if value else None


def _coordinates(image: Image.Image) -> tuple[float | None, float | None]:
    gps = image.getexif().get_ifd(34853)
    latitude = _coordinate(gps.get(2), gps.get(1), {"N", "S"})
    longitude = _coordinate(gps.get(4), gps.get(3), {"E", "W"})
    return latitude, longitude


def _coordinate(values: object, reference: object, directions: set[str]) -> float | None:
    if not isinstance(values, tuple) or len(values) != 3:
        return None
    direction = _text(reference)
    if direction not in directions:
        return None
    try:
        degrees, minutes, seconds = (float(value) for value in values)
    except (TypeError, ValueError):
        return None
    coordinate = degrees + minutes / 60 + seconds / 3600
    return -coordinate if direction in {"S", "W"} else coordinate


def _text(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("ascii", errors="ignore").upper()
    return str(value).upper()


def srgb_image(image: Image.Image) -> Image.Image:
    """The image as RGB in sRGB, the space Instagram, TikTok and Edits assume for JPEGs.

    iPhone photos are Display P3; dropping the profile without converting makes them pale.
    """
    icc = image.info.get("icc_profile")
    rgb = _rgb_image(image)
    if not icc:
        return rgb
    profile = ImageCms.ImageCmsProfile(io.BytesIO(icc))
    if profile.profile.xcolor_space != "RGB ":
        return rgb
    converted = ImageCms.profileToProfile(rgb, profile, SRGB, outputMode="RGB")
    assert converted is not None  # None only for in-place conversion
    return converted


def _rgb_image(image: Image.Image) -> Image.Image:
    if image.mode == "RGB":
        return image.copy()
    if image.mode in {"RGBA", "LA"}:
        background = Image.new("RGB", image.size, "white")
        alpha = image.getchannel("A")
        background.paste(image.convert("RGB"), mask=alpha)
        return background
    return image.convert("RGB")
