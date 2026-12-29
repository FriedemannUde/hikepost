"""A finished reel as a review folder: stills, heard words, measurements, caption and criteria.

An agent cannot play a video; the folder is what it sees of the reel instead.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from math import ceil
from pathlib import Path

import numpy as np

from hikepost.config import artifacts_directory, cache_directory
from hikepost.domain.models import StrictModel
from hikepost.media import contact_sheet, cuts, speech
from hikepost.media.video import black_segments, inspect_video, read_audio, read_frames

REVIEWS_DIRECTORY = "reviews"
CRITERIA_FILE = "reel-criteria.md"
SOUND_FILE = "sound.txt"
SHEET_SUFFIX = ".jpg"
MODEL_DIRECTORY = "whisper-small"
# Decoded frames are held in memory; reels are far shorter.
MAX_SECONDS = 180.0
# Shorter than one frame, so a single black one counts.
MIN_BLACK_SECONDS = 0.01


class ReviewError(Exception):
    pass


class ReelFacts(StrictModel):
    seconds: float
    cuts: list[float]
    late_overlays: list[float]
    # Start and end of black passages; usually a gap between clips.
    black: list[tuple[float, float]]
    loudness_db_every_half_second: list[float]


@dataclass(frozen=True, slots=True)
class Review:
    folder: Path
    facts: ReelFacts
    heard: dict[int, str]


def review_directory(workspace: Path, video: Path) -> Path:
    return artifacts_directory(workspace) / REVIEWS_DIRECTORY / video.stem


def load_criteria(workspace: Path) -> str | None:
    path = artifacts_directory(workspace) / CRITERIA_FILE
    return path.read_text(encoding="utf-8") if path.is_file() else None


def speech_model_directory() -> Path:
    return cache_directory(MODEL_DIRECTORY)


def write_review(
    video: Path,
    folder: Path,
    caption: str | None = None,
    criteria: str | None = None,
    sound: str | None = None,
) -> Review:
    """Write the review folder of a reel, replacing an earlier one.

    `sound` lists what is heard, as in the folder's sound file; without it, speech is
    recognised. A sound file newer than the video is kept, so corrections to it last.
    """
    details = inspect_video(video)
    if details.duration_seconds > MAX_SECONDS:
        raise ReviewError(f"{video.name} is longer than {MAX_SECONDS:.0f} s")
    audio = read_audio(video, speech.SAMPLE_RATE) if details.has_audio else np.zeros(0, np.float32)
    sound_path = folder / SOUND_FILE
    if sound is None and _is_newer(sound_path, video):
        sound = sound_path.read_text(encoding="utf-8")
    heard = _recognised(audio) if sound is None else parse_sound(sound)
    sheets = contact_sheet.contact_sheets(
        read_frames(video, contact_sheet.FRAME_RATE, contact_sheet.FRAME_SIZE), heard
    )
    frames = read_frames(video, cuts.FRAME_RATE, cuts.FRAME_SIZE)
    found_cuts = cuts.find_cuts(frames)
    facts = ReelFacts(
        seconds=round(details.duration_seconds, 2),
        cuts=found_cuts,
        late_overlays=cuts.find_late_overlays(frames, found_cuts),
        black=black_segments(video, MIN_BLACK_SECONDS),
        loudness_db_every_half_second=_loudness(audio),
    )
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob(f"*{SHEET_SUFFIX}"):
        if old.stem.isdigit():
            old.unlink()
    for number, sheet in enumerate(sheets, start=1):
        sheet.save(folder / f"{number}{SHEET_SUFFIX}", quality=88)
    rows = ceil(details.duration_seconds / contact_sheet.ROW_SECONDS)
    _write(sound_path, sound if sound is not None else _format_sound(heard, rows))
    _write(folder / "facts.json", facts.model_dump_json(indent=2))
    _write(folder / "caption.txt", caption)
    _write(folder / "criteria.md", criteria)
    return Review(folder, facts, heard)


def parse_sound(text: str) -> dict[int, str]:
    """What is heard, by row of the contact sheets, from lines of a second, a tab and words."""
    rows: dict[int, list[str]] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        second, _, words = line.partition("\t")
        try:
            row = int(float(second) // contact_sheet.ROW_SECONDS)
        except ValueError:
            raise ReviewError(f"Line {number} of the sound file has no second and tab") from None
        rows.setdefault(row, []).append(words.strip())
    return {row: " ".join(filter(None, words)) for row, words in rows.items()}


def _format_sound(heard: Mapping[int, str], rows: int) -> str:
    return "".join(
        f"{row * contact_sheet.ROW_SECONDS}\t{heard.get(row, '')}\n" for row in range(rows)
    )


def _recognised(audio: np.ndarray) -> dict[int, str]:
    rows: dict[int, list[str]] = {}
    for word in speech.recognise_words(audio, speech_model_directory()):
        rows.setdefault(int(word.seconds // contact_sheet.ROW_SECONDS), []).append(word.text)
    return {row: " ".join(words) for row, words in rows.items()}


def _loudness(audio: np.ndarray) -> list[float]:
    window = speech.SAMPLE_RATE // 2
    return [
        round(float(10 * np.log10(np.mean(audio[start : start + window] ** 2) + 1e-9)), 1)
        for start in range(0, len(audio), window)
    ]


def _is_newer(path: Path, other: Path) -> bool:
    return path.is_file() and path.stat().st_mtime > other.stat().st_mtime


def _write(path: Path, text: str | None) -> None:
    if text is None:
        path.unlink(missing_ok=True)
    else:
        path.write_text(text, encoding="utf-8")
