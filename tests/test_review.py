"""A wrong time stamp or lost word sends the reviewer after faults the reel does not have."""

import subprocess
from pathlib import Path

import imageio_ffmpeg  # type: ignore[import-untyped]
import numpy as np
import pytest

from hikepost.media import contact_sheet, cuts
from hikepost.media.video import black_segments, read_frames
from hikepost.pipeline.review import SOUND_FILE, ReviewError, parse_sound, write_review


@pytest.fixture
def reel(tmp_path: Path) -> Path:
    """Red until 1.9 s, one black frame at 2.5 s, else blue; silent."""
    path = tmp_path / "reel.mp4"
    picture = (
        "color=red:size=90x160:rate=30:duration=1.9[a];"
        "color=blue:size=90x160:rate=30:duration=1.1,"
        "drawbox=color=black:t=fill:enable='eq(n,18)'[b];[a][b]concat"
    )
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            *("-loglevel", "error", "-f", "lavfi", "-i", picture),
            *("-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)),
        ],
        check=True,
    )
    return path


def test_a_frame_shows_what_is_on_screen_at_its_time(reel: Path) -> None:
    frames = read_frames(reel, contact_sheet.FRAME_RATE, contact_sheet.FRAME_SIZE)
    red = [bool(frame[240, 135, 0] > 128) for frame in frames]
    assert [index / contact_sheet.FRAME_RATE for index, is_red in enumerate(red) if is_red][-1] == (
        1.75
    )


def test_cut_and_black_frame_are_timed(reel: Path) -> None:
    assert cuts.find_cuts(read_frames(reel, cuts.FRAME_RATE, cuts.FRAME_SIZE))[0] == 1.9
    [(start, end)] = black_segments(reel, 0.01)
    assert (round(start, 2), round(end, 2)) == (2.5, 2.53)


def test_a_fast_pan_is_no_cut() -> None:
    width, height = cuts.FRAME_SIZE
    scenery = np.random.default_rng(1).integers(0, 255, (height, 400, 3), np.uint8)
    pan = np.stack([scenery[:, step * 5 : step * 5 + width] for step in range(60)])
    assert cuts.find_cuts(pan) == []


@pytest.mark.parametrize(("card_frame", "late"), [(30, []), (34, [1.13]), (50, [])])
def test_a_card_just_after_a_cut_is_late(card_frame: int, late: list[float]) -> None:
    width, height = cuts.FRAME_SIZE
    shots = np.random.default_rng(1).integers(0, 100, (2, height, width, 3), np.uint8)
    frames = np.repeat(shots, 30, axis=0)
    frames[30:] += 100
    frames[card_frame:, 20:40, 5:50] = 255
    assert cuts.find_cuts(frames)[0] == 1.0
    assert cuts.find_late_overlays(frames, [1.0]) == late


def test_words_land_in_the_row_of_their_second() -> None:
    assert parse_sound("0\tHallo\n1.5\tWelt\n5\tMuh\n\n8\t\n") == {0: "Hallo Welt", 2: "Muh", 4: ""}
    with pytest.raises(ReviewError, match="Line 2"):
        parse_sound("0\tHallo\nohne Zeit\n")


def test_corrected_words_survive_the_next_run(reel: Path, tmp_path: Path) -> None:
    folder = tmp_path / "review"
    write_review(reel, folder, caption="Hallo", sound="0\tStille\n")
    (folder / "9.jpg").write_bytes(b"left over from a longer reel")
    (folder / SOUND_FILE).write_text("0\tFanfare\n", encoding="utf-8")
    review = write_review(reel, folder)
    assert review.heard == {0: "Fanfare"}
    assert (folder / SOUND_FILE).read_text(encoding="utf-8") == "0\tFanfare\n"
    names = {path.name for path in folder.iterdir()}
    assert names == {"1.jpg", "2.jpg", "facts.json", SOUND_FILE}
