import math
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, replace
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


@dataclass(frozen=True, slots=True)
class RouteTrack:
    points: tuple[TrackPoint, ...]
    cumulative_distances_m: tuple[float, ...]
    # Totals shown on the slide and in the facts: computed from the points unless the
    # author sets them (with_totals).
    distance_m: float
    ascent_m: float | None
    descent_m: float | None

    def with_totals(
        self,
        distance_m: float | None = None,
        ascent_m: float | None = None,
        descent_m: float | None = None,
    ) -> "RouteTrack":
        return replace(
            self,
            distance_m=self.distance_m if distance_m is None else distance_m,
            ascent_m=self.ascent_m if ascent_m is None else ascent_m,
            descent_m=self.descent_m if descent_m is None else descent_m,
        )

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


def elevation_facts(track: RouteTrack, loop_tolerance_m: float) -> list[tuple[str, str]]:
    """Elevation as (key, value) pairs: one "elevation" figure when the route ends near its
    start height (a loop or out-and-back), otherwise "ascent" and "descent"."""
    if track.ascent_m is None or track.descent_m is None:
        return []
    if abs(track.ascent_m - track.descent_m) < loop_tolerance_m:
        return [("elevation", format_elevation(track.ascent_m))]
    return [
        ("ascent", format_elevation(track.ascent_m)),
        ("descent", format_elevation(track.descent_m)),
    ]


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
    for child in element:
        if _local_name(child.tag) == "ele":
            elevation = _finite(child.text)
    return TrackPoint(latitude=latitude, longitude=longitude, elevation=elevation)


def _track(points: tuple[TrackPoint, ...]) -> RouteTrack:
    distances = [0.0]
    for previous, current in pairwise(points):
        distances.append(distances[-1] + _terrain_distance_m(previous, current))
    ascent, descent = _elevation_change(points)
    return RouteTrack(
        points=points,
        cumulative_distances_m=tuple(distances),
        distance_m=distances[-1],
        ascent_m=ascent,
        descent_m=descent,
    )


def _terrain_distance_m(previous: TrackPoint, current: TrackPoint) -> float:
    # Distance along the slope, as Komoot counts it; on steep tours it is a few percent
    # longer than the distance on the map.
    flat = haversine_m(previous, current)
    if previous.elevation is None or current.elevation is None:
        return flat
    return math.hypot(flat, current.elevation - previous.elevation)


def _elevation_change(points: tuple[TrackPoint, ...]) -> tuple[float | None, float | None]:
    # Komoot exports DEM-corrected elevations, so summing raw deltas matches its totals.
    elevations = [point.elevation for point in points if point.elevation is not None]
    if len(elevations) < 2:
        return None, None
    deltas = [current - previous for previous, current in pairwise(elevations)]
    return sum(delta for delta in deltas if delta > 0), -sum(delta for delta in deltas if delta < 0)


def _finite(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]
