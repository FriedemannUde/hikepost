"""Cuts of a video, found where the picture jumps, and overlays that miss one."""

import numpy as np

FRAME_RATE = 30
# Small frames are enough to see a cut and hide film grain and compression.
FRAME_SIZE = (54, 96)
MIN_JUMP = 12.0
MIN_JUMP_OVER_NEIGHBOURS = 3.0
NEIGHBOURS = 4
# An overlay that comes this soon after a cut looks like a slip, not like a choice.
LATE_FRAMES = 12
MIN_PIXEL_CHANGE = 30.0
# Share of the picture; above it the picture itself changes.
OVERLAY_AREA = (0.01, 0.5)


def find_cuts(frames: np.ndarray) -> list[float]:
    """Seconds of the cuts in RGB frames at FRAME_RATE.

    A cut is a single jump; in a fast pan the neighbouring frames jump as well.
    """
    jumps = np.abs(np.diff(frames.astype(np.int16), axis=0)).mean(axis=(1, 2, 3))
    return [
        _seconds(index)
        for index, jump in enumerate(jumps)
        if jump > MIN_JUMP and _stands_out(jumps, index)
    ]


def find_late_overlays(frames: np.ndarray, cuts: list[float]) -> list[float]:
    """Seconds at which a text or card pops up within LATE_FRAMES after one of the cuts."""
    changes = np.abs(np.diff(frames.astype(np.int16), axis=0)).mean(axis=3)
    areas = (changes > MIN_PIXEL_CHANGE).mean(axis=(1, 2))
    smallest, largest = OVERLAY_AREA
    late = []
    for cut in cuts:
        after = round(cut * FRAME_RATE)
        for index in range(after, min(after + LATE_FRAMES, len(areas))):
            if smallest < areas[index] < largest and _stands_out(areas, index, after):
                late.append(_seconds(index))
    return late


def _stands_out(changes: np.ndarray, index: int, first: int = 0) -> bool:
    start = max(first, index - NEIGHBOURS)
    around = np.delete(changes[start : index + NEIGHBOURS + 1], index - start)
    return bool(
        changes[index] >= around.max(initial=0.0)
        and changes[index] > MIN_JUMP_OVER_NEIGHBOURS * np.median(around)
    )


def _seconds(index: int) -> float:
    """Time of the first frame after the change at `index`."""
    return round((index + 1) / FRAME_RATE, 2)
