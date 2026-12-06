import math
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path

MAX_GPX_BYTES = 20_000_000
MAX_TRACK_POINTS = 200_000
EARTH_RADIUS_M = 6_371_008.8


class RouteFileError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class TrackPoint:
    latitude: float
    longitude: float
    elevation: float | None
    time: datetime | None


@dataclass(frozen=True, slots=True)
class RouteTrack:
    points: tuple[TrackPoint, ...]
    cumulative_distances_m: tuple[float, ...]
    ascent_m: float | None
    descent_m: float | None
    duration: timedelta | None

    @property
    def distance_m(self) -> float:
        return self.cumulative_distances_m[-1]

    @property
    def elevation_profile(self) -> list[tuple[float, float]]:
        return [
            (distance, point.elevation)
            for distance, point in zip(self.cumulative_distances_m, self.points, strict=True)
            if point.elevation is not None
        ]


def read_route(path: Path) -> RouteTrack:
    if path.stat().st_size > MAX_GPX_BYTES:
        raise RouteFileError("GPX file is too large")
    data = path.read_bytes()
    # Rejecting DTDs blocks entity-expansion and external-entity payloads.
    if b"<!doctype" in data.lower() or b"<!entity" in data.lower():
        raise RouteFileError("GPX file must not contain a DTD")
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as error:
        raise RouteFileError("GPX file is not valid XML") from error
    points = _points(root, "trkpt") or _points(root, "rtept")
    if len(points) < 2:
        raise RouteFileError("GPX file needs at least two track points")
    return _track(tuple(points))


def haversine_m(first: TrackPoint, second: TrackPoint) -> float:
    latitude_1 = math.radians(first.latitude)
    latitude_2 = math.radians(second.latitude)
    delta_latitude = latitude_2 - latitude_1
    delta_longitude = math.radians(second.longitude - first.longitude)
    value = (
        math.sin(delta_latitude / 2) ** 2
        + math.cos(latitude_1) * math.cos(latitude_2) * math.sin(delta_longitude / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(value))


def format_distance(meters: float) -> str:
    return f"{meters / 1000:.1f} km".replace(".", ",")


def format_elevation(meters: float) -> str:
    return f"{round(meters):,} m".replace(",", ".")


def format_duration(duration: timedelta) -> str:
    minutes = int(duration.total_seconds() // 60)
    return f"{minutes // 60}:{minutes % 60:02d} h"


def _points(root: ElementTree.Element, tag: str) -> list[TrackPoint]:
    points: list[TrackPoint] = []
    for element in root.iter():
        if _local_name(element.tag) != tag:
            continue
        if len(points) >= MAX_TRACK_POINTS:
            raise RouteFileError("GPX file has too many points")
        points.append(_point(element))
    return points


def _point(element: ElementTree.Element) -> TrackPoint:
    latitude = _finite(element.get("lat"))
    longitude = _finite(element.get("lon"))
    if latitude is None or not -90 <= latitude <= 90:
        raise RouteFileError("GPX point has an invalid latitude")
    if longitude is None or not -180 <= longitude <= 180:
        raise RouteFileError("GPX point has an invalid longitude")
    elevation: float | None = None
    time: datetime | None = None
    for child in element:
        name = _local_name(child.tag)
        if name == "ele":
            elevation = _finite(child.text)
        elif name == "time":
            time = _timestamp(child.text)
    return TrackPoint(latitude=latitude, longitude=longitude, elevation=elevation, time=time)


def _track(points: tuple[TrackPoint, ...]) -> RouteTrack:
    distances = [0.0]
    for previous, current in pairwise(points):
        distances.append(distances[-1] + haversine_m(previous, current))
    ascent, descent = _elevation_change(points)
    return RouteTrack(
        points=points,
        cumulative_distances_m=tuple(distances),
        ascent_m=ascent,
        descent_m=descent,
        duration=_duration(points),
    )


def _elevation_change(points: tuple[TrackPoint, ...]) -> tuple[float | None, float | None]:
    # Komoot exports DEM-corrected elevations, so summing raw deltas matches its totals.
    elevations = [point.elevation for point in points if point.elevation is not None]
    if len(elevations) < 2:
        return None, None
    deltas = [current - previous for previous, current in pairwise(elevations)]
    return sum(delta for delta in deltas if delta > 0), -sum(delta for delta in deltas if delta < 0)


def _duration(points: tuple[TrackPoint, ...]) -> timedelta | None:
    start, end = points[0].time, points[-1].time
    if start is None or end is None or end <= start:
        return None
    return end - start


def _finite(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.strip())
    except ValueError:
        return None


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]
