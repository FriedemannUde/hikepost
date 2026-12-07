import io
import math
import os
import re
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx
from PIL import Image

TILE_SIZE = 256
USER_AGENT = "hikepost/0.0.0 (local single-user CLI)"
OPEN_FREE_MAP_INDEX = "https://tiles.openfreemap.org/planet"
_OPEN_FREE_MAP_TEMPLATE = re.compile(
    r"https://tiles\.openfreemap\.org/planet/([A-Za-z0-9_]{1,64})/\{z\}/\{x\}/\{y\}\.pbf"
)


class TileFetchError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class TileSource:
    name: str
    url_template: str
    max_zoom: int
    content_type: str
    max_bytes: int


TERRAIN_TILES = TileSource(
    name="terrarium",
    url_template="https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png",
    max_zoom=15,
    content_type="image/png",
    max_bytes=2_000_000,
)


def tile_client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=httpx.Timeout(15.0),
        follow_redirects=False,
    )


def open_free_map(client: httpx.Client) -> TileSource:
    """Resolve OpenFreeMap's current, versioned vector-tile URL from its TileJSON."""
    try:
        response = client.get(OPEN_FREE_MAP_INDEX)
        response.raise_for_status()
        index = response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise TileFetchError("Cannot read the OpenFreeMap tile index") from error
    tiles = index.get("tiles") if isinstance(index, dict) else None
    template = tiles[0] if isinstance(tiles, list) and tiles else None
    match = _OPEN_FREE_MAP_TEMPLATE.fullmatch(template) if isinstance(template, str) else None
    if match is None:
        raise TileFetchError("OpenFreeMap tile index has an unexpected tile URL")
    return TileSource(
        name=f"openfreemap-{match[1]}",
        url_template=match[0],
        max_zoom=14,
        content_type="application/vnd.mapbox-vector-tile",
        max_bytes=8_000_000,
    )


def fetch_tile[T](
    client: httpx.Client,
    source: TileSource,
    zoom: int,
    x: int,
    y: int,
    cache_directory: Path,
    decode: Callable[[bytes], T],
) -> T:
    """Return one decoded tile; `decode` must raise TileFetchError for invalid data."""
    extension = source.url_template.rsplit(".", 1)[-1]
    cache_path = cache_directory / source.name / str(zoom) / str(x) / f"{y}.{extension}"
    if cache_path.is_file():
        try:
            return decode(cache_path.read_bytes())
        except TileFetchError:
            cache_path.unlink()
    try:
        response = client.get(source.url_template.format(z=zoom, x=x, y=y))
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise TileFetchError(
            f"Cannot download map tile {zoom}/{x}/{y} from {source.name}"
        ) from error
    if not response.headers.get("content-type", "").startswith(source.content_type):
        raise TileFetchError(f"Map tile {zoom}/{x}/{y} from {source.name} has the wrong type")
    if len(response.content) > source.max_bytes:
        raise TileFetchError(f"Map tile {zoom}/{x}/{y} from {source.name} is too large")
    tile = decode(response.content)
    _write_cache(cache_path, response.content)
    return tile


def stitch_raster(
    client: httpx.Client,
    source: TileSource,
    zoom: int,
    left: float,
    top: float,
    width: float,
    height: float,
    cache_directory: Path,
) -> Image.Image:
    """Return the world-pixel rectangle at `zoom` of a raster source as one image."""
    first_x, last_x = math.floor(left / TILE_SIZE), math.floor((left + width) / TILE_SIZE)
    first_y, last_y = math.floor(top / TILE_SIZE), math.floor((top + height) / TILE_SIZE)
    tile_count = 2**zoom
    mosaic = Image.new(
        "RGB", ((last_x - first_x + 1) * TILE_SIZE, (last_y - first_y + 1) * TILE_SIZE)
    )
    for tile_x in range(first_x, last_x + 1):
        for tile_y in range(first_y, last_y + 1):
            if not 0 <= tile_y < tile_count:
                continue
            tile = fetch_tile(
                client,
                source,
                zoom,
                tile_x % tile_count,
                tile_y,
                cache_directory,
                decode_raster_tile,
            )
            mosaic.paste(tile, ((tile_x - first_x) * TILE_SIZE, (tile_y - first_y) * TILE_SIZE))
    offset_x = left - first_x * TILE_SIZE
    offset_y = top - first_y * TILE_SIZE
    return mosaic.crop(
        (
            round(offset_x),
            round(offset_y),
            round(offset_x + width),
            round(offset_y + height),
        )
    )


def decode_raster_tile(data: bytes) -> Image.Image:
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            if image.size != (TILE_SIZE, TILE_SIZE):
                raise TileFetchError("Map tile has unexpected dimensions")
            return image.convert("RGB")
    except (OSError, ValueError) as error:
        raise TileFetchError("Map tile is not a valid image") from error


def _write_cache(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)
