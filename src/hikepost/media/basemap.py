"""Draw the route-slide base map from OpenMapTiles vector data plus terrain."""

import math
from collections.abc import Callable, Iterable, Sequence
from functools import cache, partial
from pathlib import Path

import httpx
from PIL import Image, ImageDraw

from hikepost.media.fonts import Font
from hikepost.media.fonts import font as load_font
from hikepost.media.terrain import ContourLine, Terrain, shade
from hikepost.media.tiles import TILE_SIZE, TileFetchError, TileSource, fetch_tile, open_free_map
from hikepost.media.vector_tile import (
    LINESTRING,
    POINT,
    POLYGON,
    Coordinate,
    Feature,
    VectorTileError,
    decode_layers,
)
from hikepost.media.viewport import Viewport

ATTRIBUTION = (
    "© OpenStreetMap-Mitwirkende · OpenFreeMap · © OpenMapTiles · Höhen: Mapzen Terrain Tiles"
)
SUPERSAMPLE = 2
BASE_LAYERS = frozenset(
    {
        "landcover",
        "landuse",
        "park",
        "water",
        "waterway",
        "transportation",
        "building",
        "place",
        "mountain_peak",
        "poi",
    }
)
# Below this zoom, huts come from zoom-14 tiles, which are the only ones that carry them all.
DETAIL_POI_ZOOM = 13

PAPER = (233, 236, 205)
LAND_FILLS: tuple[tuple[tuple[int, int, int], frozenset[str]], ...] = (
    ((236, 236, 206), frozenset({"farmland"})),
    ((226, 234, 190), frozenset({"grass", "meadow"})),
    ((232, 229, 222), frozenset({"residential", "suburb", "neighbourhood"})),
    ((214, 230, 214), frozenset({"wetland"})),
    ((238, 230, 206), frozenset({"sand", "beach"})),
    ((226, 224, 218), frozenset({"rock", "bare_rock", "scree"})),
    ((176, 208, 146), frozenset({"wood", "forest"})),
    ((206, 226, 178), frozenset({"park"})),
    ((240, 247, 252), frozenset({"ice", "glacier"})),
)
WATER = (140, 196, 232)
BUILDING = (204, 198, 192)
ROAD_WIDTHS = {
    "motorway": 6.0,
    "trunk": 5.5,
    "primary": 5.0,
    "secondary": 4.5,
    "tertiary": 4.0,
    "minor": 3.0,
    "service": 2.0,
}
MAJOR_ROADS = frozenset({"motorway", "trunk", "primary", "secondary"})
ROAD_CASING = (180, 176, 168, 255)
MAJOR_ROAD_CASING = (214, 160, 60, 255)
MAJOR_ROAD = (252, 206, 96, 255)
ROAD = (255, 255, 255, 255)
TRACK = (130, 120, 105, 230)
PATH = (90, 80, 70, 235)
RAIL = (100, 100, 104, 255)
AERIALWAY = (70, 70, 76, 210)
CONTOUR = (150, 120, 90)

INK = (60, 62, 66)
QUIET_INK = (100, 102, 106)
PEAK = (64, 66, 70)
HUT_BACKGROUND = (255, 255, 255, 200)
HUT_SYMBOL = (64, 66, 70, 255)
ICON_SUPERSAMPLE = 4
HALO = (255, 255, 255, 230)

HUT_SUBCLASSES = frozenset({"alpine_hut", "wilderness_hut"})
HUT_CLASSES = frozenset({"restaurant", "lodging", "shelter", "cafe", "bar"})
PLACE_ORDER = {
    "city": 0,
    "town": 1,
    "village": 2,
    "suburb": 3,
    "hamlet": 4,
    "locality": 5,
    "isolated_dwelling": 6,
}
NEAR_ROUTE_PX = 40
ROUTE_CLEARANCE_PX = 8
# Diagonal fallbacks let a label clear a route that passes the icon on several sides.
CORNER_POSITIONS = ("above_left", "above_right", "below_left", "below_right")

Box = tuple[float, float, float, float]
Features = dict[str, list[Feature]]
Point = tuple[float, float]


def load_features(
    client: httpx.Client, viewport: Viewport, size: tuple[int, int], cache_directory: Path
) -> Features:
    """Return the vector features in the slide rectangle, projected to slide pixels."""
    source = open_free_map(client)
    zoom = min(viewport.zoom, source.max_zoom)
    detail_pois = DETAIL_POI_ZOOM <= viewport.zoom < source.max_zoom
    layers = BASE_LAYERS - {"poi"} if detail_pois else BASE_LAYERS
    features = _project_tiles(client, source, zoom, layers, viewport, size, cache_directory)
    if detail_pois:
        features |= _project_tiles(
            client, source, source.max_zoom, frozenset({"poi"}), viewport, size, cache_directory
        )
    return features


def draw_base_map(features: Features, terrain: Terrain, size: tuple[int, int]) -> Image.Image:
    """Land cover lit by the terrain, then contours, water lines, roads, paths and buildings."""
    width, height = size
    land = Image.new("RGB", (width * SUPERSAMPLE, height * SUPERSAMPLE), PAPER)
    land_cover = features.get("landcover", []) + features.get("landuse", [])
    land_cover += features.get("park", [])
    for color, classes in LAND_FILLS:
        _fill(land, (f for f in land_cover if _class_in(f, classes)), color)
    _fill(land, features.get("water", []), WATER)
    base = shade(land.resize(size, Image.Resampling.LANCZOS), terrain).convert("RGBA")
    lines = Image.new("RGBA", land.size)
    _draw_contours(lines, terrain.contours)
    _draw_network(lines, features)
    base.alpha_composite(lines.resize(size, Image.Resampling.LANCZOS))
    return base


def draw_labels(
    image: Image.Image,
    features: Features,
    route: Sequence[Point],
    reserved: Sequence[Box],
    bounds: Box,
) -> None:
    """Label huts and peaks on the route first, then places and the other summits and huts."""
    labeler = _Labeler(image, bounds, list(reserved), _route_boxes(route))
    candidates: list[tuple[tuple[float, ...], Callable[[], None]]] = []
    for feature in features.get("poi", []):
        name, point = _name(feature), _point(feature)
        if name and point and _is_hut(feature, name):
            near = _distance(point, route) <= NEAR_ROUTE_PX
            candidates.append(((0 if near else 4,), partial(labeler.hut, name, point)))
    for feature in features.get("mountain_peak", []):
        name, point = _name(feature), _point(feature)
        if not name or not point or feature.properties.get("class") not in ("peak", "volcano"):
            continue
        elevation = feature.properties.get("ele")
        caption = f"({elevation:.0f} m)" if isinstance(elevation, int | float) else None
        rank = _number(feature.properties.get("rank"), 99)
        height = _number(elevation, 0)
        near = _distance(point, route) <= NEAR_ROUTE_PX
        candidates.append(
            ((1 if near else 3, rank, -height), partial(labeler.peak, name, caption, point))
        )
    for feature in features.get("place", []):
        name, point = _name(feature), _point(feature)
        order = PLACE_ORDER.get(str(feature.properties.get("class")), 9)
        if name and point:
            rank = _number(feature.properties.get("rank"), 99)
            priority = 2 if order <= 2 else 5 if order <= 4 else 6
            candidates.append(((priority, order, rank), partial(labeler.place, name, point, order)))
    for _, place_label in sorted(candidates, key=lambda candidate: candidate[0]):
        place_label()


class _Labeler:
    def __init__(
        self, image: Image.Image, bounds: Box, blocked: list[Box], route: list[Box]
    ) -> None:
        self.image = image
        self.draw = ImageDraw.Draw(image)
        self.bounds = bounds
        self.blocked = blocked
        self.route = route
        self.seen: set[str] = set()

    def place(self, name: str, point: Point, order: int) -> None:
        if name in self.seen:
            return
        if order <= 1:
            font, color = load_font(30, "demibold"), INK
        elif order == 2:
            font, color = load_font(27, "medium"), INK
        elif order <= 4:
            font, color = load_font(22, "medium"), INK
        else:
            font, color = load_font(18, "medium"), QUIET_INK
        box = _grow(self.draw.textbbox(point, name, font=font, anchor="mm", stroke_width=4), 3)
        if self._free(box, text=True):
            self._text(point, name, font, color, "mm", 4)
            self._take(name, box)

    def peak(self, name: str, caption: str | None, point: Point) -> None:
        if name in self.seen:
            return
        x, y = point
        icon = (x - 10, y - 10, x + 10, y + 8)
        lines = [(name, load_font(20, "medium"), INK)]
        if caption:
            lines.append((caption, load_font(19, "medium"), INK))
        block = self._block(
            point, icon, lines, ("below", "right", "left", "above", *CORNER_POSITIONS)
        )
        if block is None:
            return
        self.draw.polygon(
            (x - 10, y + 7, x + 10, y + 7, x, y - 10), fill=PEAK, outline=HALO, width=1
        )
        self._take(name, icon, block)

    def hut(self, name: str, point: Point) -> None:
        if name in self.seen:
            return
        x, y = point
        icon = (x - 11, y - 11, x + 11, y + 11)
        lines = [(name, load_font(20, "medium"), INK)]
        block = self._block(
            point, icon, lines, ("right", "left", "below", "above", *CORNER_POSITIONS)
        )
        if block is None:
            return
        symbol = _hut_symbol()
        self.image.alpha_composite(symbol, (round(icon[0]), round(icon[1])))
        self._take(name, icon, block)

    def _block(
        self,
        point: Point,
        icon: Box,
        lines: list[tuple[str, Font, tuple[int, int, int]]],
        positions: Iterable[str],
    ) -> Box | None:
        """Draw text lines beside an icon at the first free position; the icon may sit on
        the route, the text may not."""
        if not self._free(icon, text=False):
            return None
        sizes = [
            self.draw.textbbox((0, 0), text, font=font, anchor="lt", stroke_width=3)
            for text, font, _ in lines
        ]
        widths = [right - left for left, _, right, _ in sizes]
        heights = [bottom - top for _, top, _, bottom in sizes]
        block_width, block_height = max(widths), sum(heights)
        x, y = point
        gap = 4
        origins = {
            "below": (x - block_width / 2, icon[3] + gap),
            "above": (x - block_width / 2, icon[1] - gap - block_height),
            "right": (icon[2] + gap, y - block_height / 2),
            "left": (icon[0] - gap - block_width, y - block_height / 2),
            "above_left": (icon[0] - block_width, icon[1] - gap - block_height),
            "above_right": (icon[2], icon[1] - gap - block_height),
            "below_left": (icon[0] - block_width, icon[3] + gap),
            "below_right": (icon[2], icon[3] + gap),
        }
        for position in positions:
            left, top = origins[position]
            block = (left, top, left + block_width, top + block_height)
            if not self._free(_grow(block, 2), text=True):
                continue
            line_top = top
            for (text, font, color), line_width, line_height in zip(
                lines, widths, heights, strict=True
            ):
                if position in ("below", "above"):
                    line_left = left + (block_width - line_width) / 2
                elif position.endswith("left"):
                    line_left = left + block_width - line_width
                else:
                    line_left = left
                self._text((line_left, line_top), text, font, color, "lt", 3)
                line_top += line_height
            return _grow(block, 2)
        return None

    def _text(
        self,
        point: Point,
        text: str,
        font: Font,
        color: tuple[int, int, int],
        anchor: str,
        halo: int,
    ) -> None:
        self.draw.text(
            point,
            text,
            font=font,
            fill=color,
            anchor=anchor,
            stroke_width=halo,
            stroke_fill=HALO,
        )

    def _free(self, box: Box, text: bool) -> bool:
        left, top, right, bottom = self.bounds
        if box[0] < left or box[1] < top or box[2] > right or box[3] > bottom:
            return False
        obstacles = self.blocked + self.route if text else self.blocked
        return not any(_overlaps(box, obstacle) for obstacle in obstacles)

    def _take(self, name: str, *boxes: Box) -> None:
        self.blocked.extend(boxes)
        self.seen.add(name)


@cache
def _hut_symbol() -> Image.Image:
    """A translucent white tile with a dark house, 22 px square."""
    unit = ICON_SUPERSAMPLE
    size = 22 * unit
    symbol = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(symbol)
    draw.rounded_rectangle(
        (unit, unit, size - unit, size - unit),
        5 * unit,
        fill=HUT_BACKGROUND,
        outline=HUT_SYMBOL,
        width=round(1.2 * unit),
    )
    center = size / 2
    draw.polygon(
        (center - 6 * unit, center, center, center - 6 * unit, center + 6 * unit, center),
        fill=HUT_SYMBOL,
    )
    draw.rectangle(
        (center - 4 * unit, center, center + 4 * unit, center + 5 * unit), fill=HUT_SYMBOL
    )
    return symbol.resize((22, 22), Image.Resampling.LANCZOS)


def _project_tiles(
    client: httpx.Client,
    source: TileSource,
    zoom: int,
    layers: frozenset[str],
    viewport: Viewport,
    size: tuple[int, int],
    cache_directory: Path,
) -> Features:
    width, height = size
    tile_span = TILE_SIZE * 2.0 ** (viewport.zoom - zoom)
    right = viewport.left + width / viewport.scale
    bottom = viewport.top + height / viewport.scale
    tile_count = 2**zoom
    decode = partial(_decode_vector_tile, layers=layers)
    projected: Features = {}
    for tile_x in range(math.floor(viewport.left / tile_span), math.floor(right / tile_span) + 1):
        for tile_y in range(
            max(0, math.floor(viewport.top / tile_span)),
            min(tile_count - 1, math.floor(bottom / tile_span)) + 1,
        ):
            tile = fetch_tile(
                client, source, zoom, tile_x % tile_count, tile_y, cache_directory, decode
            )

            def to_slide(
                coordinate: Coordinate, tile_x: int = tile_x, tile_y: int = tile_y
            ) -> Coordinate:
                u, v = coordinate
                return (
                    ((tile_x + u) * tile_span - viewport.left) * viewport.scale,
                    ((tile_y + v) * tile_span - viewport.top) * viewport.scale,
                )

            for layer, features in tile.items():
                projected.setdefault(layer, []).extend(
                    Feature(
                        feature.geometry_type,
                        feature.properties,
                        tuple(tuple(map(to_slide, part)) for part in feature.parts),
                        feature.holes,
                    )
                    for feature in features
                )
    return projected


def _decode_vector_tile(data: bytes, layers: frozenset[str]) -> dict[str, list[Feature]]:
    try:
        return decode_layers(data, layers)
    except VectorTileError as error:
        raise TileFetchError("Vector map tile is not valid") from error


def _fill(image: Image.Image, features: Iterable[Feature], color: tuple[int, int, int]) -> None:
    mask = Image.new("L", image.size)
    draw = ImageDraw.Draw(mask)
    for feature in features:
        if feature.geometry_type != POLYGON:
            continue
        for ring, is_hole in zip(feature.parts, feature.holes, strict=True):
            draw.polygon(_scaled(ring), fill=0 if is_hole else 255)
    image.paste(color, (0, 0, *image.size), mask)


def _draw_contours(image: Image.Image, contours: Sequence[ContourLine]) -> None:
    draw = ImageDraw.Draw(image)
    for contour in contours:
        draw.line(
            [(float(x) * SUPERSAMPLE, float(y) * SUPERSAMPLE) for x, y in contour.points],
            fill=(*CONTOUR, 95 if contour.is_index else 50),
            width=round((1.4 if contour.is_index else 0.9) * SUPERSAMPLE),
            joint="curve",
        )


def _draw_network(image: Image.Image, features: Features) -> None:
    draw = ImageDraw.Draw(image)
    for feature in _lines(features.get("waterway", [])):
        river = feature.properties.get("class") in ("river", "canal")
        _stroke(draw, feature, (*WATER, 255), 3.0 if river else 1.6)
    transport = list(_lines(features.get("transportation", [])))
    roads = [
        feature
        for feature in transport
        if feature.properties.get("class") in ROAD_WIDTHS
        and feature.properties.get("brunnel") != "tunnel"
    ]
    for feature in roads:
        road_class = str(feature.properties["class"])
        casing = MAJOR_ROAD_CASING if road_class in MAJOR_ROADS else ROAD_CASING
        _stroke(draw, feature, casing, ROAD_WIDTHS[road_class] + 2.2)
    for feature in roads:
        road_class = str(feature.properties["class"])
        color = MAJOR_ROAD if road_class in MAJOR_ROADS else ROAD
        _stroke(draw, feature, color, ROAD_WIDTHS[road_class])
    for feature in transport:
        line_class = feature.properties.get("class")
        if line_class == "path":
            _dashed(draw, feature, PATH, 1.7, 5, 4)
        elif line_class == "track":
            _dashed(draw, feature, TRACK, 1.8, 9, 4)
        elif line_class == "rail" and feature.properties.get("brunnel") != "tunnel":
            _stroke(draw, feature, RAIL, 3.2)
            _dashed(draw, feature, ROAD, 1.4, 8, 8)
        elif line_class == "aerialway":
            _stroke(draw, feature, AERIALWAY, 1.4)
    for feature in features.get("building", []):
        if feature.geometry_type == POLYGON:
            for ring, is_hole in zip(feature.parts, feature.holes, strict=True):
                if not is_hole:
                    draw.polygon(_scaled(ring), fill=(*BUILDING, 255))


def _lines(features: Iterable[Feature]) -> Iterable[Feature]:
    return (feature for feature in features if feature.geometry_type == LINESTRING)


def _stroke(
    draw: ImageDraw.ImageDraw, feature: Feature, color: tuple[int, ...], width: float
) -> None:
    for part in feature.parts:
        draw.line(_scaled(part), fill=color, width=round(width * SUPERSAMPLE), joint="curve")


def _dashed(
    draw: ImageDraw.ImageDraw,
    feature: Feature,
    color: tuple[int, ...],
    width: float,
    dash: float,
    gap: float,
) -> None:
    pixel_width = round(width * SUPERSAMPLE)
    for part in feature.parts:
        points = _scaled(part)
        drawing, remaining = True, dash * SUPERSAMPLE
        for (x0, y0), (x1, y1) in zip(points, points[1:], strict=False):
            length = math.hypot(x1 - x0, y1 - y0)
            done = 0.0
            while length - done > 1e-6:
                step = min(remaining, length - done)
                if drawing:
                    start, end = done / length, (done + step) / length
                    draw.line(
                        (
                            x0 + (x1 - x0) * start,
                            y0 + (y1 - y0) * start,
                            x0 + (x1 - x0) * end,
                            y0 + (y1 - y0) * end,
                        ),
                        fill=color,
                        width=pixel_width,
                    )
                done += step
                remaining -= step
                if remaining <= 1e-6:
                    drawing = not drawing
                    remaining = (dash if drawing else gap) * SUPERSAMPLE


def _scaled(part: Sequence[Coordinate]) -> list[Coordinate]:
    return [(x * SUPERSAMPLE, y * SUPERSAMPLE) for x, y in part]


def _route_boxes(route: Sequence[Point]) -> list[Box]:
    boxes: list[Box] = []
    last: Point | None = None
    for x, y in route:
        if last is None or math.hypot(x - last[0], y - last[1]) >= ROUTE_CLEARANCE_PX:
            boxes.append(
                (
                    x - ROUTE_CLEARANCE_PX,
                    y - ROUTE_CLEARANCE_PX,
                    x + ROUTE_CLEARANCE_PX,
                    y + ROUTE_CLEARANCE_PX,
                )
            )
            last = (x, y)
    return boxes


def _distance(point: Point, route: Sequence[Point]) -> float:
    x, y = point
    return min(
        (math.hypot(x - route_x, y - route_y) for route_x, route_y in route), default=math.inf
    )


def _class_in(feature: Feature, classes: frozenset[str]) -> bool:
    return (
        feature.properties.get("class") in classes or feature.properties.get("subclass") in classes
    )


def _is_hut(feature: Feature, name: str) -> bool:
    # OpenMapTiles has no hut class; mountain huts mostly arrive as named restaurants.
    if feature.properties.get("subclass") in HUT_SUBCLASSES:
        return True
    return "hütte" in name.lower() and feature.properties.get("class") in HUT_CLASSES


def _name(feature: Feature) -> str | None:
    name = feature.properties.get("name:de") or feature.properties.get("name")
    return name.strip() or None if isinstance(name, str) else None


def _point(feature: Feature) -> Point | None:
    if feature.geometry_type != POINT or not feature.parts:
        return None
    return feature.parts[0][0]


def _number(value: object, default: float) -> float:
    return float(value) if isinstance(value, int | float) else default


def _grow(box: Box, margin: float) -> Box:
    return (box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin)


def _overlaps(first: Box, second: Box) -> bool:
    return (
        first[0] < second[2]
        and first[2] > second[0]
        and first[1] < second[3]
        and first[3] > second[1]
    )
