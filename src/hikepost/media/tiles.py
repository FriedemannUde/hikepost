import io
import math
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

import httpx
from PIL import Image

TILE_SIZE = 256
MAX_TILE_BYTES = 2_000_000
USER_AGENT = "hikepost/0.0.0 (local single-user CLI)"


class TileFetchError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class TileSource:
    name: str
    url_template: str
    max_zoom: int
    attribution: str


OPEN_TOPO_MAP = TileSource(
    name="opentopomap",
    url_template="https://a.tile.opentopomap.org/{z}/{x}/{y}.png",
    max_zoom=17,
    attribution="© OpenStreetMap contributors, SRTM | © OpenTopoMap (CC-BY-SA)",
)


def stitch_tiles(
    source: TileSource,
    zoom: int,
    left: float,
    top: float,
    width: float,
    height: float,
    cache_directory: Path,
) -> Image.Image:
    """Return the world-pixel rectangle at `zoom` as one image."""
    first_x, last_x = math.floor(left / TILE_SIZE), math.floor((left + width) / TILE_SIZE)
    first_y, last_y = math.floor(top / TILE_SIZE), math.floor((top + height) / TILE_SIZE)
    tile_count = 2**zoom
    mosaic = Image.new(
        "RGB",
        ((last_x - first_x + 1) * TILE_SIZE, (last_y - first_y + 1) * TILE_SIZE),
        (230, 230, 225),
    )
    with httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=httpx.Timeout(15.0),
        follow_redirects=False,
    ) as client:
        for tile_x in range(first_x, last_x + 1):
            for tile_y in range(first_y, last_y + 1):
                if not 0 <= tile_y < tile_count:
                    continue
                tile = _tile(client, source, zoom, tile_x % tile_count, tile_y, cache_directory)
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


def _tile(
    client: httpx.Client,
    source: TileSource,
    zoom: int,
    x: int,
    y: int,
    cache_directory: Path,
) -> Image.Image:
    cache_path = cache_directory / source.name / str(zoom) / str(x) / f"{y}.png"
    if cache_path.is_file():
        try:
            return _decode_tile(cache_path.read_bytes())
        except TileFetchError:
            cache_path.unlink()
    url = source.url_template.format(z=zoom, x=x, y=y)
    try:
        response = client.get(url)
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise TileFetchError(
            f"Cannot download map tile {zoom}/{x}/{y} from {source.name}"
        ) from error
    if not response.headers.get("content-type", "").startswith("image/"):
        raise TileFetchError(f"Map tile {zoom}/{x}/{y} is not an image")
    if len(response.content) > MAX_TILE_BYTES:
        raise TileFetchError(f"Map tile {zoom}/{x}/{y} is too large")
    tile = _decode_tile(response.content)
    _write_cache(cache_path, response.content)
    return tile


def _decode_tile(data: bytes) -> Image.Image:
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
