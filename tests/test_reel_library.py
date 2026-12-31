"""Marking a reel moves the only copy of its video, cover and texts."""

import unicodedata
from pathlib import Path

import pytest

from hikepost.storage.reels import ReelLibrary, ReelLibraryError, ReelState


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "artifacts" / "reels"
    for folder in ("open/43 Gipfel", "open/43b Gipfel", "posted/2 Stunden später"):
        (root / folder).mkdir(parents=True)
        (root / folder / "caption.txt").write_text(folder)
    return root


def test_marking_moves_the_folder_with_its_files(root: Path, tmp_path: Path) -> None:
    library = ReelLibrary(tmp_path)
    for _ in range(2):
        reel = library.mark("43b", ReelState.POSTED)
        assert reel.folder == root / "posted" / "43b Gipfel"
        assert reel.edits_project == "posted 43b Gipfel"
    assert (reel.folder / "caption.txt").read_text() == "open/43b Gipfel"
    assert not (root / "open" / "43b Gipfel").exists()
    assert (root / "open" / "43 Gipfel").is_dir()


@pytest.mark.parametrize(
    "name", ["2 Stunden später", unicodedata.normalize("NFD", "2 Stunden später")]
)
def test_a_reel_without_a_number_is_found_by_its_name(
    root: Path, tmp_path: Path, name: str
) -> None:
    assert ReelLibrary(tmp_path).mark(name, ReelState.SHELVED).state is ReelState.SHELVED


@pytest.mark.parametrize("reference", ["2", "4", "Gipfel", "../43 Gipfel", ""])
def test_an_unknown_reel_is_refused(root: Path, tmp_path: Path, reference: str) -> None:
    with pytest.raises(ReelLibraryError, match="No reel"):
        ReelLibrary(tmp_path).mark(reference, ReelState.POSTED)


def test_a_number_used_twice_is_refused(root: Path, tmp_path: Path) -> None:
    (root / "shelved" / "43 Anderes Reel").mkdir(parents=True)
    with pytest.raises(ReelLibraryError, match="several"):
        ReelLibrary(tmp_path).mark("43", ReelState.POSTED)


def test_missing_and_misplaced_files_are_named(root: Path, tmp_path: Path) -> None:
    folder = root / "open" / "43 Gipfel"
    for name in ("cover (See).jpg", "tiktok.txt", "youtube.txt", "titelbild.jpg", ".DS_Store"):
        (folder / name).touch()
    (folder / "extras").mkdir()
    reel = ReelLibrary(tmp_path).find("43")
    assert reel.missing() == ["cover.jpg", "reel.mp4"]
    assert reel.misplaced() == ["titelbild.jpg"]
    (folder / "reel.mov").touch()
    assert reel.missing() == ["cover.jpg"]
