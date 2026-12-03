import math
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from hikepost.media.route import (
    RouteTrack,
    format_distance,
    format_duration,
    format_elevation,
    haversine_m,
)
from hikepost.media.tiles import TILE_SIZE, TileSource, stitch_tiles

MAP_HEIGHT = 960
ROUTE_BOX = (90, 180, 990, 900)
# Upscaling tiles keeps map labels legible on a phone; the zoom is picked to stay in range.
MIN_TILE_SCALE = 1.4
MAX_TILE_SCALE = 2 * MIN_TILE_SCALE
SUPERSAMPLE = 3
SAME_PLACE_M = 150
MARGIN = 60

ROUTE_COLOR = (232, 89, 36)
START_COLOR = (46, 125, 50)
INK = (33, 37, 34)
MUTED = (112, 117, 111)
GRID = (214, 210, 200)
PANEL = (250, 248, 243)

FONT_PATH = Path("/System/Library/Fonts/Avenir Next.ttc")
FONT_INDEX = {"bold": 0, "demibold": 2, "medium": 5}

Font = ImageFont.FreeTypeFont | ImageFont.ImageFont


@dataclass(frozen=True, slots=True)
class Viewport:
    zoom: int
    scale: float
    left: float
    top: float

    def project(self, latitude: float, longitude: float) -> tuple[float, float]:
        x, y = _world_pixel(latitude, longitude, self.zoom)
        return (x - self.left) * self.scale, (y - self.top) * self.scale


def render_route_slide(
    track: RouteTrack,
    title: str,
    size: tuple[int, int],
    tiles: TileSource,
    cache_directory: Path,
) -> Image.Image:
    width, height = size
    canvas = Image.new("RGB", size, PANEL)
    viewport = _fit_viewport(track, tiles.max_zoom)
    base_map = stitch_tiles(
        tiles,
        viewport.zoom,
        viewport.left,
        viewport.top,
        width / viewport.scale,
        MAP_HEIGHT / viewport.scale,
        cache_directory,
    )
    canvas.paste(base_map.resize((width, MAP_HEIGHT), Image.Resampling.LANCZOS), (0, 0))
    _draw_route(canvas, track, viewport)
    draw = ImageDraw.Draw(canvas, "RGBA")
    _draw_title(draw, title, width)
    _draw_attribution(draw, tiles.attribution, width)
    _draw_stats(draw, track, width)
    _draw_profile(canvas, track, (MARGIN + 130, MAP_HEIGHT + 175, width - MARGIN, height - 55))
    return canvas


def _fit_viewport(track: RouteTrack, max_zoom: int) -> Viewport:
    world = [_world_pixel(point.latitude, point.longitude, 0) for point in track.points]
    min_x, max_x = min(x for x, _ in world), max(x for x, _ in world)
    min_y, max_y = min(y for _, y in world), max(y for _, y in world)
    box_left, box_top, box_right, box_bottom = ROUTE_BOX
    fit_at_zoom_0 = min(
        (box_right - box_left) / max(max_x - min_x, 1e-9),
        (box_bottom - box_top) / max(max_y - min_y, 1e-9),
    )
    zoom = max(0, min(max_zoom, math.floor(math.log2(fit_at_zoom_0 / MIN_TILE_SCALE))))
    scale = min(fit_at_zoom_0 / 2**zoom, MAX_TILE_SCALE)
    center_x = (min_x + max_x) / 2 * 2**zoom
    center_y = (min_y + max_y) / 2 * 2**zoom
    return Viewport(
        zoom=zoom,
        scale=scale,
        left=center_x - (box_left + box_right) / 2 / scale,
        top=center_y - (box_top + box_bottom) / 2 / scale,
    )


def _world_pixel(latitude: float, longitude: float, zoom: int) -> tuple[float, float]:
    size = TILE_SIZE * 2**zoom
    sine = math.sin(math.radians(max(-85.05112878, min(85.05112878, latitude))))
    x = (longitude + 180) / 360 * size
    y = (0.5 - math.log((1 + sine) / (1 - sine)) / (4 * math.pi)) * size
    return x, y


def _draw_route(canvas: Image.Image, track: RouteTrack, viewport: Viewport) -> None:
    width = canvas.width
    overlay = Image.new("RGBA", (width * SUPERSAMPLE, MAP_HEIGHT * SUPERSAMPLE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    line = [
        (x * SUPERSAMPLE, y * SUPERSAMPLE)
        for x, y in (viewport.project(point.latitude, point.longitude) for point in track.points)
    ]
    draw.line(line, fill=(255, 255, 255, 235), width=15 * SUPERSAMPLE, joint="curve")
    draw.line(line, fill=(*ROUTE_COLOR, 255), width=9 * SUPERSAMPLE, joint="curve")
    start, end = track.points[0], track.points[-1]
    if haversine_m(start, end) > SAME_PLACE_M:
        _draw_marker(draw, line[-1], INK)
    _draw_marker(draw, line[0], START_COLOR)
    smooth = overlay.resize((width, MAP_HEIGHT), Image.Resampling.LANCZOS)
    map_area = canvas.crop((0, 0, width, MAP_HEIGHT)).convert("RGBA")
    canvas.paste(Image.alpha_composite(map_area, smooth).convert("RGB"), (0, 0))


def _draw_marker(
    draw: ImageDraw.ImageDraw, center: tuple[float, float], color: tuple[int, ...]
) -> None:
    x, y = center
    outer, inner = 21 * SUPERSAMPLE, 15 * SUPERSAMPLE
    draw.ellipse((x - outer, y - outer, x + outer, y + outer), fill=(255, 255, 255, 255))
    draw.ellipse((x - inner, y - inner, x + inner, y + inner), fill=(*color, 255))


def _draw_title(draw: ImageDraw.ImageDraw, title: str, width: int) -> None:
    padding_x, padding_y = 30, 16
    for size in range(46, 26, -2):
        font = _font(size, "demibold")
        if draw.textlength(title, font=font) <= width - 2 * MARGIN - 2 * padding_x:
            break
    left, top, right, bottom = draw.textbbox((MARGIN + padding_x, 0), title, font=font, anchor="la")
    text_height = bottom - top
    chip_top = 56
    draw.rounded_rectangle(
        (MARGIN, chip_top, right + padding_x, chip_top + text_height + 2 * padding_y),
        radius=(text_height + 2 * padding_y) // 2,
        fill=(255, 255, 255, 235),
    )
    draw.text((MARGIN + padding_x, chip_top + padding_y - top), title, font=font, fill=INK)


def _draw_attribution(draw: ImageDraw.ImageDraw, attribution: str, width: int) -> None:
    font = _font(17, "medium")
    left, top, right, bottom = draw.textbbox((0, 0), attribution, font=font)
    x = width - 14 - (right - left)
    y = MAP_HEIGHT - 12 - (bottom - top)
    draw.rectangle(
        (x - 8, y - 5 + top, width, MAP_HEIGHT),
        fill=(255, 255, 255, 190),
    )
    draw.text((x - left, y), attribution, font=font, fill=MUTED)


def _draw_stats(draw: ImageDraw.ImageDraw, track: RouteTrack, width: int) -> None:
    items = [(format_distance(track.distance_m), "DISTANCE")]
    if track.ascent_m is not None and track.descent_m is not None:
        items.append((format_elevation(track.ascent_m), "ASCENT"))
        items.append((format_elevation(track.descent_m), "DESCENT"))
    if track.duration is not None:
        items.append((format_duration(track.duration), "DURATION"))
    column_width = (width - 2 * MARGIN) / len(items)
    value_font, label_font = _font(48, "bold"), _font(21, "demibold")
    for index, (value, label) in enumerate(items):
        x = MARGIN + index * column_width
        draw.text((x, MAP_HEIGHT + 40), value, font=value_font, fill=INK)
        draw.text((x, MAP_HEIGHT + 106), label, font=label_font, fill=MUTED)


def _draw_profile(
    canvas: Image.Image,
    track: RouteTrack,
    box: tuple[int, int, int, int],
) -> None:
    profile = track.elevation_profile
    if len(profile) < 2 or track.distance_m <= 0:
        return
    left, top, right, bottom = box
    lowest = min(elevation for _, elevation in profile)
    highest = max(elevation for _, elevation in profile)
    span = max(highest - lowest, 1.0)
    chart_width, chart_height = right - left, bottom - top
    points = [
        (
            distance / track.distance_m * chart_width * SUPERSAMPLE,
            (1 - (elevation - lowest) / span) * chart_height * SUPERSAMPLE,
        )
        for distance, elevation in profile
    ]
    overlay = Image.new("RGBA", (chart_width * SUPERSAMPLE, chart_height * SUPERSAMPLE))
    chart = ImageDraw.Draw(overlay)
    floor = chart_height * SUPERSAMPLE
    chart.polygon([(0, floor), *points, (points[-1][0], floor)], fill=(*ROUTE_COLOR, 60))
    chart.line(points, fill=(*ROUTE_COLOR, 255), width=4 * SUPERSAMPLE, joint="curve")
    draw = ImageDraw.Draw(canvas, "RGBA")
    draw.line((left, top, right, top), fill=GRID, width=2)
    draw.line((left, bottom, right, bottom), fill=GRID, width=2)
    smooth = overlay.resize((chart_width, chart_height), Image.Resampling.LANCZOS)
    canvas.paste(smooth, (left, top), smooth)
    font = _font(24, "demibold")
    for elevation, y in ((highest, top), (lowest, bottom)):
        draw.text((left - 16, y), format_elevation(elevation), font=font, fill=MUTED, anchor="rm")


def _font(size: int, weight: str) -> Font:
    try:
        return ImageFont.truetype(FONT_PATH, size, index=FONT_INDEX[weight])
    except OSError:
        return ImageFont.load_default(size=size)
