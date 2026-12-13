"""Reel media are read from the input folder only and written to a folder outside the repo."""

from pathlib import Path

import pytest
from PIL import Image

from hikepost.pipeline.reel import ReelMediaError, grade_reel_media


@pytest.fixture
def input_directory(tmp_path: Path) -> Path:
    directory = tmp_path / "input"
    directory.mkdir()
    Image.new("RGB", (40, 30), (60, 170, 190)).save(directory / "lake.jpg")
    (tmp_path / "outside.jpg").write_bytes((directory / "lake.jpg").read_bytes())
    (directory / "link.jpg").symlink_to(tmp_path / "outside.jpg")
    return directory


@pytest.mark.parametrize("name", ["../outside.jpg", "link.jpg", "missing.jpg", "notes.md"])
def test_rejects_files_outside_the_input_folder(input_directory: Path, name: str) -> None:
    (input_directory / "notes.md").write_text("notes")
    with pytest.raises(ReelMediaError):
        grade_reel_media(input_directory, [name], 1.0, input_directory.parent / "graded")


def test_grades_a_photo_once(input_directory: Path) -> None:
    destination = input_directory.parent / "graded"
    [media] = grade_reel_media(input_directory, ["lake.jpg"], 1.0, destination)
    graded = media.path
    assert graded == destination / "lake-look100.jpg"
    assert not media.hdr_source
    with Image.open(graded) as image:
        assert image.size == (40, 30)
        assert image.getpixel((0, 0)) != (60, 170, 190)
    modified = graded.stat().st_mtime_ns
    grade_reel_media(input_directory, ["lake.jpg"], 1.0, destination)
    assert graded.stat().st_mtime_ns == modified
