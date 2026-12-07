import math
from collections.abc import Sequence
from dataclasses import dataclass

from hikepost.media.tiles import TILE_SIZE

MAX_ZOOM = 17
# Upscaling the map keeps labels and line work legible on a phone.
MIN_SCALE = 1.4
MAX_SCALE = 2 * MIN_SCALE
_EQUATOR_M_PER_PIXEL = 156_543.03392


@dataclass(frozen=True, slots=True)
class Viewport:
    """Web-Mercator world pixels at `zoom`, scaled by `scale` onto the slide."""

    zoom: int
    scale: float
    left: float
    top: float

    def project(self, latitude: float, longitude: float) -> tuple[float, float]:
        x, y = world_pixel(latitude, longitude, self.zoom)
        return (x - self.left) * self.scale, (y - self.top) * self.scale

    def latitude_at(self, y: float) -> float:
        world_y = self.top + y / self.scale
        mercator = math.pi * (1 - 2 * world_y / (TILE_SIZE * 2**self.zoom))
        return math.degrees(math.atan(math.sinh(mercator)))

    def meters_per_pixel(self, latitude: float) -> float:
        return _EQUATOR_M_PER_PIXEL * math.cos(math.radians(latitude)) / 2.0**self.zoom / self.scale


def world_pixel(latitude: float, longitude: float, zoom: int) -> tuple[float, float]:
    size = TILE_SIZE * 2**zoom
    sine = math.sin(math.radians(max(-85.05112878, min(85.05112878, latitude))))
    x = (longitude + 180) / 360 * size
    y = (0.5 - math.log((1 + sine) / (1 - sine)) / (4 * math.pi)) * size
    return x, y


def fit_viewport(
    coordinates: Sequence[tuple[float, float]], box: tuple[int, int, int, int]
) -> Viewport:
    """Fit (latitude, longitude) pairs into the slide-pixel `box`."""
    world = [world_pixel(latitude, longitude, 0) for latitude, longitude in coordinates]
    min_x, max_x = min(x for x, _ in world), max(x for x, _ in world)
    min_y, max_y = min(y for _, y in world), max(y for _, y in world)
    box_left, box_top, box_right, box_bottom = box
    fit_at_zoom_0 = min(
        (box_right - box_left) / max(max_x - min_x, 1e-9),
        (box_bottom - box_top) / max(max_y - min_y, 1e-9),
    )
    zoom = max(0, min(MAX_ZOOM, math.floor(math.log2(fit_at_zoom_0 / MIN_SCALE))))
    scale = min(fit_at_zoom_0 / 2**zoom, MAX_SCALE)
    center_x = (min_x + max_x) / 2 * 2**zoom
    center_y = (min_y + max_y) / 2 * 2**zoom
    return Viewport(
        zoom=zoom,
        scale=scale,
        left=center_x - (box_left + box_right) / 2 / scale,
        top=center_y - (box_top + box_bottom) / 2 / scale,
    )
