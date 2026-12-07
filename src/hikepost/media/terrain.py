"""Contour lines and a light hillshade from Mapzen Terrarium terrain tiles."""

import math
from dataclasses import dataclass
from pathlib import Path

import contourpy
import httpx
import numpy as np
import numpy.typing as npt
from PIL import Image

from hikepost.media.tiles import TERRAIN_TILES, stitch_raster
from hikepost.media.viewport import Viewport

FloatArray = npt.NDArray[np.float64]

# Cartographic convention: light from the north-west, so the eye reads summits as raised.
SUN_AZIMUTH = 315
SUN_ALTITUDE = 45
SHADOW_STRENGTH = 0.35
HIGHLIGHT_STRENGTH = 0.15
# (interval, index interval) pairs; the first that keeps the map readable wins.
CONTOUR_INTERVALS = ((10, 50), (20, 100), (50, 250), (100, 500), (200, 1000))
MAX_CONTOURS = 70
MIN_CONTOUR_POINTS = 8


@dataclass(frozen=True, slots=True)
class ContourLine:
    elevation_m: float
    is_index: bool
    points: FloatArray  # (n, 2) slide pixels


@dataclass(frozen=True, slots=True)
class Terrain:
    elevation_m: FloatArray  # one value per slide pixel; rows run south, columns east
    meters_per_pixel: float
    contours: tuple[ContourLine, ...]


def load_terrain(
    client: httpx.Client,
    viewport: Viewport,
    size: tuple[int, int],
    cache_directory: Path,
) -> Terrain:
    width, height = size
    # One zoom level deeper than the map gives smooth contours after upscaling.
    zoom = min(viewport.zoom + 1, TERRAIN_TILES.max_zoom)
    factor = 2.0 ** (zoom - viewport.zoom)
    raster = stitch_raster(
        client,
        TERRAIN_TILES,
        zoom,
        viewport.left * factor,
        viewport.top * factor,
        width / viewport.scale * factor,
        height / viewport.scale * factor,
        cache_directory,
    )
    channels = np.asarray(raster, dtype=np.float64)
    meters = channels[..., 0] * 256 + channels[..., 1] + channels[..., 2] / 256 - 32768
    resized = Image.fromarray(meters.astype(np.float32)).resize(size, Image.Resampling.BICUBIC)
    elevation = _blur(np.asarray(resized, dtype=np.float64), 1.5)
    meters_per_pixel = viewport.meters_per_pixel(viewport.latitude_at(height / 2))
    return Terrain(elevation, meters_per_pixel, _contours(elevation))


def shade(base: Image.Image, terrain: Terrain) -> Image.Image:
    """Darken slopes facing away from the sun and lift those facing it; flat land is unchanged."""
    slope_south, slope_east = np.gradient(terrain.elevation_m, terrain.meters_per_pixel)
    # Surface normal in (east, north, up); image rows run south, so the north slope flips sign.
    normal = np.stack((-slope_east, slope_south, np.ones_like(slope_east)))
    normal /= np.linalg.norm(normal, axis=0)
    azimuth, altitude = math.radians(SUN_AZIMUTH), math.radians(SUN_ALTITUDE)
    sun = np.array(
        (
            math.sin(azimuth) * math.cos(altitude),
            math.cos(azimuth) * math.cos(altitude),
            math.sin(altitude),
        )
    )
    relative = np.clip(np.tensordot(sun, normal, axes=1), 0, 1) / math.sin(altitude)
    shadow = (np.clip(1 - relative, 0, 1) * SHADOW_STRENGTH)[..., None]
    highlight = (np.clip(relative - 1, 0, 1) * HIGHLIGHT_STRENGTH)[..., None]
    rgb = np.asarray(base.convert("RGB"), dtype=np.float64) / 255
    rgb = rgb * (1 - shadow)
    rgb = rgb + (1 - rgb) * highlight
    return Image.fromarray((np.clip(rgb, 0, 1) * 255).astype(np.uint8))


def _contours(elevation: FloatArray) -> tuple[ContourLine, ...]:
    lowest, highest = float(elevation.min()), float(elevation.max())
    interval, index_interval = next(
        (pair for pair in CONTOUR_INTERVALS if (highest - lowest) / pair[0] <= MAX_CONTOURS),
        CONTOUR_INTERVALS[-1],
    )
    generator = contourpy.contour_generator(z=elevation, line_type=contourpy.LineType.Separate)
    lines: list[ContourLine] = []
    for level in range(math.ceil(lowest / interval) * interval, math.floor(highest) + 1, interval):
        for points in generator.lines(level):
            assert isinstance(points, np.ndarray)
            if len(points) >= MIN_CONTOUR_POINTS:
                lines.append(ContourLine(float(level), level % index_interval == 0, points))
    return tuple(lines)


def _blur(values: FloatArray, sigma: float) -> FloatArray:
    radius = int(3 * sigma)
    kernel = np.exp(-0.5 * (np.arange(-radius, radius + 1) / sigma) ** 2)
    kernel /= kernel.sum()
    padded = np.pad(values, radius, mode="edge")
    rows, columns = values.shape
    vertical = sum(
        weight * padded[offset : offset + rows, :] for offset, weight in enumerate(kernel)
    )
    return np.asarray(
        sum(
            weight * vertical[:, offset : offset + columns] for offset, weight in enumerate(kernel)
        ),
        dtype=np.float64,
    )
