"""Contact sheets: a video as stills with time stamps, for a viewer that cannot play it."""

from collections.abc import Mapping, Sequence

import numpy as np
from PIL import Image, ImageDraw

from hikepost.media.fonts import Font, font

FRAME_RATE = 4
FRAME_SIZE = (270, 480)
FRAMES_PER_ROW = 8
ROW_SECONDS = FRAMES_PER_ROW // FRAME_RATE
ROWS_PER_SHEET = 3
CAPTION_HEIGHT = 46
MARGIN = 8


def contact_sheets(frames: np.ndarray, heard: Mapping[int, str]) -> list[Image.Image]:
    """Sheets of RGB frames at FRAME_RATE, under each row what is `heard` in its seconds.

    The first sheet holds the first row alone, so that an opening can be judged by itself.
    """
    rows = [
        _row(start // FRAMES_PER_ROW, frames[start : start + FRAMES_PER_ROW], heard)
        for start in range(0, len(frames), FRAMES_PER_ROW)
    ]
    rest = [rows[start : start + ROWS_PER_SHEET] for start in range(1, len(rows), ROWS_PER_SHEET)]
    return [_stack(sheet) for sheet in (rows[:1], *rest)]


def _row(index: int, frames: np.ndarray, heard: Mapping[int, str]) -> Image.Image:
    width, height = FRAME_SIZE
    row = Image.new("RGB", (width * FRAMES_PER_ROW, height + CAPTION_HEIGHT), "white")
    draw = ImageDraw.Draw(row)
    for column, frame in enumerate(frames):
        left = column * width
        row.paste(Image.fromarray(frame), (left, 0))
        seconds = (index * FRAMES_PER_ROW + column) / FRAME_RATE
        draw.text(
            (left + MARGIN, MARGIN),
            f"{seconds:.2f}",
            fill="yellow",
            font=font(24, "bold"),
            stroke_width=3,
            stroke_fill="black",
        )
    text = f"Heard: {heard.get(index) or '-'}"
    draw.text((MARGIN, height), text, fill="black", font=_fitting(text, row.width - 2 * MARGIN))
    return row


def _fitting(text: str, width: int) -> Font:
    size = 32
    while size > 12 and font(size, "medium").getlength(text) > width:
        size -= 2
    return font(size, "medium")


def _stack(rows: Sequence[Image.Image]) -> Image.Image:
    sheet = Image.new("RGB", (rows[0].width, sum(row.height for row in rows)))
    top = 0
    for row in rows:
        sheet.paste(row, (0, top))
        top += row.height
    return sheet
