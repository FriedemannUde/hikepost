from pathlib import Path

import pytest
from pydantic import ValidationError

from hikepost.domain.models import RouteFigures, RouteSource
from hikepost.pipeline.render import route_track

GPX = (
    '<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
    '<trkpt lat="46.0" lon="7.0"><ele>1000</ele></trkpt>'
    '<trkpt lat="46.01" lon="7.0"><ele>1300</ele></trkpt>'
    '<trkpt lat="46.0" lon="7.0"><ele>1000</ele></trkpt>'
    "</trkseg></trk></gpx>"
)


def _route(tmp_path: Path, figures: RouteFigures) -> RouteSource:
    (tmp_path / "route.gpx").write_text(GPX, encoding="utf-8")
    return RouteSource(
        route_id="route-test",
        original_name="route.gpx",
        relative_path="route.gpx",
        snapshot_path="route.gpx",
        sha256="0" * 64,
        figures=figures,
    )


def test_author_figures_replace_computed_totals(tmp_path: Path) -> None:
    computed = route_track(_route(tmp_path, RouteFigures()), tmp_path)
    track = route_track(_route(tmp_path, RouteFigures(distance_km=2.5, ascent_m=305)), tmp_path)
    assert track.distance_m == 2500
    assert track.ascent_m == 305
    assert track.descent_m == 300  # not set, so computed from the track
    # The profile still spans the track's own length.
    assert track.cumulative_distances_m == computed.cumulative_distances_m


def test_without_figures_totals_come_from_the_track(tmp_path: Path) -> None:
    track = route_track(_route(tmp_path, RouteFigures()), tmp_path)
    assert track.distance_m == track.cumulative_distances_m[-1]
    assert track.ascent_m == 300


def test_unknown_keys_are_rejected() -> None:
    with pytest.raises(ValidationError):
        RouteFigures.model_validate_json('{"distance": 15.1}')
