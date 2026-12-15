from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from hikepost.config import ELEVATION_LOOP_TOLERANCE_M
from hikepost.media.basemap import ATTRIBUTION, draw_base_map, draw_labels, load_features
from hikepost.media.fonts import Font
from hikepost.media.fonts import font as load_font
from hikepost.media.route import (
    RouteTrack,
    elevation_facts,
    format_distance,
    format_elevation,
    haversine_m,
)
from hikepost.media.terrain import load_terrain
from hikepost.media.tiles import tile_client
from hikepost.media.viewport import fit_viewport

ELEVATION_LABELS = {"elevation": "HÖHENMETER", "ascent": "AUFSTIEG", "descent": "ABSTIEG"}
MAP_HEIGHT = 1010
CARD_TOP = 960
CARD_RADIUS = 44
ROUTE_BOX = (100, 250, 980, 900)
HEADER_HEIGHT = 230
SUPERSAMPLE = 3
SAME_PLACE_M = 150
MARGIN = 64

ACCENT = (20, 72, 180)
INK = (24, 28, 32)
MUTED = (120, 126, 132)
FAINT = (160, 164, 168)
HAIRLINE = (228, 230, 232)
WHITE = (255, 255, 255)

Point = tuple[float, float]


def render_route_slide(
    track: RouteTrack,
    title: str,
    size: tuple[int, int],
    cache_directory: Path,
) -> Image.Image:
    width, height = size
    map_size = (width, MAP_HEIGHT)
    viewport = fit_viewport(
        [(point.latitude, point.longitude) for point in track.points], ROUTE_BOX
    )
    with tile_client() as client:
        features = load_features(client, viewport, map_size, cache_directory)
        terrain = load_terrain(client, viewport, map_size, cache_directory)
    route = [viewport.project(point.latitude, point.longitude) for point in track.points]
    markers = _markers(track, route)

    canvas = Image.new("RGBA", size, (*WHITE, 255))
    base_map = draw_base_map(features, terrain, map_size)
    _draw_route(base_map, route, markers)
    title_font = _title_font(title, width)
    title_box = ImageDraw.Draw(canvas).textbbox((MARGIN, 98), title, font=title_font)
    reserved: list[tuple[float, float, float, float]] = [
        (MARGIN - 8, 60, title_box[2] + 16, title_box[3] + 12)
    ]
    reserved += [(x - 26, y - 26, x + 26, y + 26) for (x, y), _ in markers]
    draw_labels(base_map, features, route, reserved, (10, 20, width - 10, CARD_TOP - 30))
    canvas.paste(base_map, (0, 0))
    _draw_header(canvas, title, title_font)
    _draw_card(canvas, track)
    return canvas.convert("RGB")


def _markers(track: RouteTrack, route: list[Point]) -> list[tuple[Point, tuple[int, int, int]]]:
    markers = [(route[0], ACCENT)]
    if haversine_m(track.points[0], track.points[-1]) > SAME_PLACE_M:
        markers.insert(0, (route[-1], INK))
    return markers


def _draw_route(
    image: Image.Image, route: list[Point], markers: list[tuple[Point, tuple[int, int, int]]]
) -> None:
    size = (image.width * SUPERSAMPLE, image.height * SUPERSAMPLE)
    line = [(x * SUPERSAMPLE, y * SUPERSAMPLE) for x, y in route]
    layer = Image.new("RGBA", size)
    ImageDraw.Draw(layer).line(
        [(x, y + 3 * SUPERSAMPLE) for x, y in line],
        fill=(0, 0, 0, 90),
        width=16 * SUPERSAMPLE,
        joint="curve",
    )
    layer = layer.filter(ImageFilter.GaussianBlur(5 * SUPERSAMPLE))
    draw = ImageDraw.Draw(layer)
    draw.line(line, fill=(*WHITE, 255), width=13 * SUPERSAMPLE, joint="curve")
    draw.line(line, fill=(*ACCENT, 255), width=8 * SUPERSAMPLE, joint="curve")
    for (x, y), color in markers:
        _draw_marker(layer, (x * SUPERSAMPLE, y * SUPERSAMPLE), color)
    image.alpha_composite(layer.resize(image.size, Image.Resampling.LANCZOS))


def _draw_marker(layer: Image.Image, center: Point, color: tuple[int, int, int]) -> None:
    x, y = center
    shadow = Image.new("RGBA", layer.size)
    radius = 24 * SUPERSAMPLE
    offset = 3 * SUPERSAMPLE
    ImageDraw.Draw(shadow).ellipse(
        (x - radius, y - radius + offset, x + radius, y + radius + offset), fill=(0, 0, 0, 110)
    )
    layer.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(4 * SUPERSAMPLE)))
    draw = ImageDraw.Draw(layer)
    for ring_radius, fill in ((20, WHITE), (14, color), (6, WHITE)):
        radius = ring_radius * SUPERSAMPLE
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=(*fill, 255))


def _title_font(title: str, width: int) -> Font:
    draw = ImageDraw.Draw(Image.new("L", (1, 1)))
    for size in range(68, 36, -2):
        font = load_font(size, "bold")
        if draw.textlength(title, font=font) <= width - 2 * MARGIN:
            return font
    return load_font(36, "bold")


def _draw_header(canvas: Image.Image, title: str, title_font: Font) -> None:
    canvas.alpha_composite(_vertical_gradient((canvas.width, HEADER_HEIGHT), WHITE, 225, 0))
    draw = ImageDraw.Draw(canvas)
    draw.text((MARGIN, 66), "WANDERROUTE", font=load_font(22, "demibold"), fill=ACCENT)
    draw.text((MARGIN - 2, 98), title, font=title_font, fill=INK)


def _draw_card(canvas: Image.Image, track: RouteTrack) -> None:
    width, height = canvas.size
    card = (0, CARD_TOP, width, height + CARD_RADIUS)
    shadow = Image.new("RGBA", canvas.size)
    ImageDraw.Draw(shadow).rounded_rectangle(card, CARD_RADIUS, fill=(0, 0, 0, 70))
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(18)))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle(card, CARD_RADIUS, fill=WHITE)
    draw.rounded_rectangle(
        (width / 2 - 34, CARD_TOP + 16, width / 2 + 34, CARD_TOP + 22), 3, fill=HAIRLINE
    )
    _draw_stats(draw, track, width)
    _draw_profile(canvas, track, (MARGIN, CARD_TOP + 180, width - MARGIN, height - 64))
    draw.text(
        (width - MARGIN, height - 26),
        ATTRIBUTION,
        font=load_font(14, "medium"),
        fill=FAINT,
        anchor="rs",
    )


def _draw_stats(draw: ImageDraw.ImageDraw, track: RouteTrack, width: int) -> None:
    # No walking time: it depends too much on the walker to be a useful fact.
    items = [(format_distance(track.distance_m), "DISTANZ")]
    items += [
        (value, ELEVATION_LABELS[key])
        for key, value in elevation_facts(track, ELEVATION_LOOP_TOLERANCE_M)
    ]
    column_width = (width - 2 * MARGIN) / len(items)
    value_font, label_font = load_font(44, "bold"), load_font(21, "medium")
    for index, (value, label) in enumerate(items):
        x = MARGIN + index * column_width
        if index:
            draw.line((x - 22, CARD_TOP + 58, x - 22, CARD_TOP + 140), fill=HAIRLINE, width=2)
        draw.text((x, CARD_TOP + 56), label, font=label_font, fill=MUTED)
        draw.text((x, CARD_TOP + 86), value, font=value_font, fill=INK)


def _draw_profile(
    canvas: Image.Image,
    track: RouteTrack,
    box: tuple[int, int, int, int],
) -> None:
    profile = track.elevation_profile
    length = track.cumulative_distances_m[-1]
    if len(profile) < 2 or length <= 0:
        return
    left, top, right, bottom = box
    lowest = min(elevation for _, elevation in profile)
    highest = max(elevation for _, elevation in profile)
    span = max(highest - lowest, 1.0)
    chart_width, chart_height = right - left, bottom - top
    headroom = 0.08
    points = [
        (
            distance / length * chart_width * SUPERSAMPLE,
            (headroom + (1 - headroom) * (1 - (elevation - lowest) / span))
            * chart_height
            * SUPERSAMPLE,
        )
        for distance, elevation in profile
    ]
    chart_size = (chart_width * SUPERSAMPLE, chart_height * SUPERSAMPLE)
    floor = chart_size[1]
    mask = Image.new("L", chart_size)
    ImageDraw.Draw(mask).polygon([(0, floor), *points, (points[-1][0], floor)], fill=255)
    chart = Image.new("RGBA", chart_size)
    chart.paste(_vertical_gradient(chart_size, ACCENT, 110, 8), (0, 0), mask)
    ImageDraw.Draw(chart).line(points, fill=(*ACCENT, 255), width=4 * SUPERSAMPLE, joint="curve")
    draw = ImageDraw.Draw(canvas)
    for y in (top + headroom * chart_height, bottom):
        for x in range(left, right, 14):
            draw.line((x, y, min(x + 6, right), y), fill=HAIRLINE, width=2)
    canvas.alpha_composite(
        chart.resize((chart_width, chart_height), Image.Resampling.LANCZOS), (left, top)
    )
    font = load_font(20, "demibold")
    draw.text(
        (right, top + headroom * chart_height - 8),
        f"max. {format_elevation(highest)}",
        font=font,
        fill=MUTED,
        anchor="rb",
    )
    draw.text((left, bottom + 8), format_elevation(lowest), font=font, fill=MUTED, anchor="lt")


def _vertical_gradient(
    size: tuple[int, int], color: tuple[int, int, int], top_alpha: int, bottom_alpha: int
) -> Image.Image:
    width, height = size
    alpha = Image.new("L", (1, height))
    for y in range(height):
        t = y / max(height - 1, 1)
        eased = t * t * (3 - 2 * t)
        alpha.putpixel((0, y), round(top_alpha + (bottom_alpha - top_alpha) * eased))
    layer = Image.new("RGBA", size, (*color, 255))
    layer.putalpha(alpha.resize(size))
    return layer
