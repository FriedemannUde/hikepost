import html
import shutil
import tempfile
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from hikepost.config import REVIEW_PAGE_FILE, tile_cache_directory
from hikepost.domain.models import PostPackage, RouteSource, Slide, SourceAsset
from hikepost.media.fonts import font
from hikepost.media.look import apply_look, look_key, write_cube
from hikepost.media.route import RouteTrack, read_route
from hikepost.media.route_slide import render_route_slide
from hikepost.media.video import grade_video, write_poster

CANVAS_SIZE = (1080, 1350)
# What the Komoot app draws over the map in a screenshot, in pixels.
KOMOOT_TOP_BAR = 84
KOMOOT_BOTTOM_PANEL = 586
KOMOOT_BUTTON_CORNER = 300
GRADED_DIRECTORY = Path("assets") / "graded"
ROLE_LABELS = {"photo": "Foto", "route": "Route", "video": "Video"}


def slide_file_name(post: PostPackage, slide: Slide) -> str:
    """The rendered file of a slide: an MP4 for a video asset, otherwise a JPEG."""
    asset = next((asset for asset in post.assets if asset.asset_id == slide.asset_id), None)
    suffix = ".mp4" if asset is not None and asset.is_video else ".jpg"
    return f"{slide.ordinal:02d}{suffix}"


def render_post(post: PostPackage, post_directory: Path) -> PostPackage:
    rendered_directory = post_directory / "rendered"
    rendered_directory.mkdir(parents=True, exist_ok=True)
    names = {slide_file_name(post, slide) for slide in post.slides}
    for stale in rendered_directory.iterdir():
        if stale.is_file() and stale.name not in names:
            stale.unlink()
    for slide in post.slides:
        output = rendered_directory / slide_file_name(post, slide)
        video = _video_asset_path(post, post_directory, slide)
        if video is not None:
            shutil.copyfile(video, output)
        else:
            save_slide(slide_canvas(post, post_directory, slide), output)
        output.chmod(0o600)
    _write_review_page(post, post_directory)
    return post


def _video_asset_path(post: PostPackage, post_directory: Path, slide: Slide) -> Path | None:
    asset = next((asset for asset in post.assets if asset.asset_id == slide.asset_id), None)
    if asset is None or not asset.is_video:
        return None
    source = post_directory / asset.normalized_path
    if not _is_graded(slide):
        return source
    graded = post_directory / _graded_path(asset, slide, ".mp4")
    if not graded.exists():
        # ffmpeg's filter syntax cannot take the spaces of a post folder name in a path.
        with tempfile.TemporaryDirectory() as directory:
            cube = Path(directory) / "look.cube"
            write_cube(slide.look_strength, cube)
            grade_video(source, graded, cube)
    if asset.poster_path:
        poster = post_directory / _graded_path(asset, slide, ".jpg")
        if not poster.exists():
            with Image.open(post_directory / asset.poster_path) as image:
                apply_look(image, slide.look_strength).save(poster, format="JPEG", quality=90)
            poster.chmod(0o600)
    return graded


def _is_graded(slide: Slide) -> bool:
    return slide.role != "route" and slide.look_strength > 0


def _graded_path(asset: SourceAsset, slide: Slide, suffix: str) -> Path:
    """Cached graded copy of a video or its poster, keyed by asset and strength."""
    return GRADED_DIRECTORY / f"{asset.asset_id}-{look_key(slide.look_strength)}{suffix}"


def route_track(route: RouteSource, post_directory: Path) -> RouteTrack:
    """The post's GPX track with the author's totals, if any, in place of computed ones."""
    figures = route.figures
    return read_route(post_directory / route.snapshot_path).with_totals(
        distance_m=None if figures.distance_km is None else figures.distance_km * 1000,
        ascent_m=figures.ascent_m,
        descent_m=figures.descent_m,
    )


def save_slide(canvas: Image.Image, path: Path) -> None:
    canvas.save(path, format="JPEG", quality=92, optimize=True)
    path.chmod(0o600)


def slide_canvas(post: PostPackage, post_directory: Path, slide: Slide) -> Image.Image:
    """The slide as a picture; a video becomes a still."""
    if post.route is not None and slide.asset_id == post.route.route_id:
        return render_route_slide(
            route_track(post.route, post_directory),
            slide.overlay_text or post.title,
            CANVAS_SIZE,
            tile_cache_directory(),
        )
    asset = next(asset for asset in post.assets if asset.asset_id == slide.asset_id)
    if asset.is_video:
        picture = _video_still(asset, post_directory)
    else:
        with Image.open(post_directory / asset.normalized_path) as image:
            picture = image.convert("RGB")
        if slide.role == "route":
            picture = _komoot_route_map_content(picture)
    canvas = ImageOps.fit(
        picture,
        CANVAS_SIZE,
        method=Image.Resampling.LANCZOS,
        centering=(slide.crop_x, slide.crop_y),
    )
    if _is_graded(slide):
        canvas = apply_look(canvas, slide.look_strength)
    if slide.overlay_text:
        _draw_overlay(canvas, slide.overlay_text)
    return canvas


def _video_still(asset: SourceAsset, post_directory: Path) -> Image.Image:
    duration = asset.duration_seconds or 0
    # A route video's figures are complete only at its end.
    seconds = max(duration - 0.5, 0) if asset.is_route_screenshot else duration / 2
    # From the source, which has more resolution than the encoded slide video.
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "still.jpg"
        write_poster(post_directory / asset.snapshot_path, path, seconds)
        with Image.open(path) as image:
            return image.convert("RGB")


def _komoot_route_map_content(image: Image.Image) -> Image.Image:
    width, height = image.size
    cropped = image.crop((0, KOMOOT_TOP_BAR, width, height - KOMOOT_BOTTOM_PANEL)).convert("RGB")
    left, top = (side - KOMOOT_BUTTON_CORNER for side in cropped.size)
    cropped.paste("white", (left, top, cropped.width, cropped.height))
    return cropped


def _draw_overlay(canvas: Image.Image, text: str) -> None:
    draw = ImageDraw.Draw(canvas, "RGBA")
    overlay_font = font(52, "demibold")
    wrapped = "\n".join(textwrap.wrap(text, width=28))
    left, top, right, bottom = draw.multiline_textbbox(
        (0, 0), wrapped, font=overlay_font, spacing=14
    )
    margin, padding = 48, 34
    box_bottom = canvas.height - 72
    box_top = box_bottom - (bottom - top) - 2 * padding
    draw.rounded_rectangle(
        (margin, box_top, margin + (right - left) + 2 * padding, box_bottom),
        radius=28,
        fill=(0, 0, 0, 150),
    )
    draw.multiline_text(
        (margin + padding - left, box_top + padding - top),
        wrapped,
        font=overlay_font,
        fill="white",
        spacing=14,
    )


def _write_review_page(post: PostPackage, post_directory: Path) -> None:
    slides = "\n".join(
        f"<figure>{_review_media(post, post_directory, slide)}"
        f"<figcaption>{slide.ordinal}. {html.escape(ROLE_LABELS.get(slide.role, slide.role))}"
        "</figcaption></figure>"
        for slide in post.slides
    )
    questions = "".join(f"<li>{html.escape(question)}</li>" for question in post.questions)
    styles = (
        "body{font-family:system-ui;margin:2rem;max-width:1200px}"
        ".slides{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:1rem}"
        "figure{margin:0}img,video{width:100%;height:auto}figcaption{padding:.4rem 0}"
        ".caption{white-space:pre-wrap;max-width:65ch}"
    )
    page = (
        "<!doctype html>\n"
        f'<html lang="de"><meta charset="utf-8"><title>{html.escape(post.title)}</title>\n'
        f"<style>{styles}</style>\n"
        f"<h1>{html.escape(post.title)}</h1>"
        f'<p>Status: {html.escape(post.state.value)}</p><p class="caption">'
        f"{html.escape(post.caption)}</p>\n"
        f"<h2>Vor der Freigabe prüfen</h2><ul>{questions}</ul>"
        f'<div class="slides">{slides}</div></html>'
    )
    path = post_directory / REVIEW_PAGE_FILE
    path.write_text(page, encoding="utf-8")
    path.chmod(0o600)


def _review_media(post: PostPackage, post_directory: Path, slide: Slide) -> str:
    name = f"rendered/{slide_file_name(post, slide)}"
    # Slide files keep their names across renders; the version stops browsers showing a stale copy.
    source = f"{name}?v={(post_directory / name).stat().st_mtime_ns}"
    label = html.escape(slide.alt_text)
    asset = next((asset for asset in post.assets if asset.asset_id == slide.asset_id), None)
    if asset is None or not asset.is_video:
        return f'<img src="{source}" alt="{label}">'
    # VS Code's preview cannot play H.264; there the poster still shows the slide.
    poster_path = _graded_path(asset, slide, ".jpg") if _is_graded(slide) else asset.poster_path
    poster = f' poster="{poster_path}"' if asset.poster_path else ""
    return (
        f'<video src="{source}"{poster} controls playsinline preload="none" '
        f'title="{label}"></video><a href="{source}">Video öffnen</a>'
    )
