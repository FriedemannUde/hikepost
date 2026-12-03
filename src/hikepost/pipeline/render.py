import html
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from hikepost.config import tile_cache_directory
from hikepost.domain.models import PostPackage, Slide
from hikepost.media.route import read_route
from hikepost.media.route_slide import render_route_slide
from hikepost.media.tiles import OPEN_TOPO_MAP

CANVAS_SIZE = (1080, 1350)


def render_post(post: PostPackage, post_directory: Path) -> PostPackage:
    rendered_directory = post_directory / "rendered"
    rendered_directory.mkdir(parents=True, exist_ok=True)
    for slide in post.slides:
        output = rendered_directory / f"{slide.ordinal:02d}.jpg"
        canvas = _slide_canvas(post, post_directory, slide)
        canvas.save(output, format="JPEG", quality=92, optimize=True)
        output.chmod(0o600)
    _write_review_page(post, post_directory)
    return post


def _slide_canvas(post: PostPackage, post_directory: Path, slide: Slide) -> Image.Image:
    if post.route is not None and slide.asset_id == post.route.route_id:
        return render_route_slide(
            read_route(post_directory / post.route.snapshot_path),
            slide.overlay_text or post.title,
            CANVAS_SIZE,
            OPEN_TOPO_MAP,
            tile_cache_directory(),
        )
    asset = next(asset for asset in post.assets if asset.asset_id == slide.asset_id)
    with Image.open(post_directory / asset.normalized_path) as image:
        canvas = _canvas_for_role(image.convert("RGB"), slide.role)
    if slide.overlay_text:
        _draw_overlay(canvas, slide.overlay_text)
    return canvas


def _canvas_for_role(image: Image.Image, role: str) -> Image.Image:
    if role != "route":
        return ImageOps.fit(image, CANVAS_SIZE, method=Image.Resampling.LANCZOS)
    route_image = _komoot_route_map_content(image)
    return ImageOps.fit(route_image, CANVAS_SIZE, method=Image.Resampling.LANCZOS)


def _komoot_route_map_content(image: Image.Image) -> Image.Image:
    width, height = image.size
    top_crop_px = 84  # don't touch this!
    bottom_crop_px = 586  # don't touch this!
    cropped = image.crop((0, top_crop_px, width, height - bottom_crop_px)).convert("RGB")

    white_area_width_px = 300  # don't touch this!
    white_area_height_px = 300  # don't touch this!
    if white_area_width_px > 0 and white_area_height_px > 0:
        remove_x = cropped.width - white_area_width_px
        remove_y = cropped.height - white_area_height_px
        background = Image.new(
            "RGB",
            (white_area_width_px, white_area_height_px),
            (255, 255, 255),
        )
        cropped.paste(background, (remove_x, remove_y, cropped.width, cropped.height))
    return cropped


def _draw_overlay(canvas: Image.Image, text: str) -> None:
    draw = ImageDraw.Draw(canvas, "RGBA")
    draw.rounded_rectangle((48, 930, 1032, 1278), radius=32, fill=(0, 0, 0, 165))
    font = ImageFont.load_default(size=52)
    lines = textwrap.wrap(text, width=28)
    draw.multiline_text((88, 984), "\n".join(lines), font=font, fill="white", spacing=18)


def _write_review_page(post: PostPackage, post_directory: Path) -> None:
    review_directory = post_directory / "review"
    review_directory.mkdir(parents=True, exist_ok=True)
    slides = "\n".join(
        f'<figure><img src="../rendered/{slide.ordinal:02d}.jpg" '
        f'alt="{html.escape(slide.alt_text)}">'
        f"<figcaption>{slide.ordinal}. {html.escape(slide.role)}</figcaption></figure>"
        for slide in post.slides
    )
    questions = "".join(f"<li>{html.escape(question)}</li>" for question in post.questions)
    styles = (
        "body{font-family:system-ui;margin:2rem;max-width:1200px}"
        ".slides{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:1rem}"
        "figure{margin:0}img{width:100%;height:auto}figcaption{padding:.4rem 0}"
    )
    page = (
        "<!doctype html>\n"
        f'<html lang="en"><meta charset="utf-8"><title>{html.escape(post.title)}</title>\n'
        f"<style>{styles}</style>\n"
        f"<h1>{html.escape(post.title)}</h1><p>{html.escape(post.caption)}</p>\n"
        f"<h2>Review before approval</h2><ul>{questions}</ul>"
        f'<div class="slides">{slides}</div></html>'
    )
    path = review_directory / "index.html"
    path.write_text(page, encoding="utf-8")
    path.chmod(0o600)
