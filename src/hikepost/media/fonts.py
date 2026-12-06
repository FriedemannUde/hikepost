from pathlib import Path
from typing import Literal

from PIL import ImageFont

FONT_PATH = Path("/System/Library/Fonts/Avenir Next.ttc")
FONT_INDEX = {"bold": 0, "demibold": 2, "medium": 5}

Font = ImageFont.FreeTypeFont | ImageFont.ImageFont
Weight = Literal["bold", "demibold", "medium"]


def font(size: int, weight: Weight) -> Font:
    try:
        return ImageFont.truetype(FONT_PATH, size, index=FONT_INDEX[weight])
    except OSError:
        return ImageFont.load_default(size=size)
