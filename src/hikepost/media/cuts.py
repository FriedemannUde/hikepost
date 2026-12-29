"""Cuts of a video, found where the picture jumps."""

import numpy as np

FRAME_RATE = 30
# Small frames are enough to see a cut and hide film grain and compression.
FRAME_SIZE = (54, 96)
MIN_JUMP = 12.0
MIN_JUMP_OVER_NEIGHBOURS = 3.0
NEIGHBOURS = 4


def find_cuts(frames: np.ndarray) -> list[float]:
    """Seconds of the cuts in RGB frames at FRAME_RATE.

    A cut is a single jump; in a fast pan the neighbouring frames jump as well.
    """
    jumps = np.abs(np.diff(frames.astype(np.int16), axis=0)).mean(axis=(1, 2, 3))
    cuts = []
    for index, jump in enumerate(jumps):
        start = max(0, index - NEIGHBOURS)
        around = np.delete(jumps[start : index + NEIGHBOURS + 1], index - start)
        if (
            jump > MIN_JUMP
            and jump >= around.max(initial=0.0)
            and jump > MIN_JUMP_OVER_NEIGHBOURS * np.median(around)
        ):
            cuts.append(round((index + 1) / FRAME_RATE, 2))
    return cuts
