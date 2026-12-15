from pathlib import Path

import pytest

from hikepost.media.route import read_route


def _gpx(tmp_path: Path, points: str) -> Path:
    path = tmp_path / "route.gpx"
    path.write_text(
        '<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
        f"{points}</trkseg></trk></gpx>",
        encoding="utf-8",
    )
    return path


def test_distance_follows_the_slope(tmp_path: Path) -> None:
    # About 1,000 m north and 300 m up: the slope is sqrt(1000² + 300²) ≈ 1,044 m long.
    track = read_route(
        _gpx(
            tmp_path,
            '<trkpt lat="46.0" lon="7.0"><ele>1000</ele></trkpt>'
            '<trkpt lat="46.008993" lon="7.0"><ele>1300</ele></trkpt>',
        )
    )
    assert track.distance_m == pytest.approx(1044, abs=1)


def test_distance_without_elevation_is_flat(tmp_path: Path) -> None:
    track = read_route(
        _gpx(tmp_path, '<trkpt lat="46.0" lon="7.0"/><trkpt lat="46.008993" lon="7.0"/>')
    )
    assert track.distance_m == pytest.approx(1000, abs=1)
