"""The hikepost colour look, as a 3D LUT shared by photos (Pillow) and videos (ffmpeg).

It adds no global tint: colours already in the picture get richer, pale ones more than vivid
ones (vibrance per hue), so pale glacier water stays apart from sand and saturated lakes do
not clip. Blues are darkened slightly for a deep sky; neutrals such as snow and rock stay.
"""

from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

DEFAULT_LOOK_STRENGTH = 1.0
MAX_LOOK_STRENGTH = 1.5
LUT_SIZE = 33
# Hue centre (degrees), width, vibrance amount, value change at full saturation.
HUE_ADJUSTMENTS = (
    (40.0, 22.0, 0.9, 0.03),  # gold: autumn leaves, sand
    (95.0, 40.0, 0.8, 0.0),  # green: meadows
    (180.0, 18.0, 0.9, 0.0),  # turquoise: glacier water
    (215.0, 28.0, 0.9, -0.10),  # blue: sky, glacier ice
    (320.0, 30.0, 0.2, 0.0),  # pink: flowers
)
LUMA = np.array([0.2126, 0.7152, 0.0722])


def apply_look(image: Image.Image, strength: float) -> Image.Image:
    if strength <= 0:
        return image
    return image.convert("RGB").filter(_lut_filter(_key(strength)))


def write_cube(strength: float, path: Path) -> None:
    """Write the look as a .cube file (for ffmpeg's lut3d and photo apps)."""
    table = _table(_key(strength))
    lines = [f'TITLE "hikepost look {_key(strength)}"', f"LUT_3D_SIZE {LUT_SIZE}"]
    lines += [f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in table]
    path.write_text("\n".join(lines) + "\n", encoding="ascii")


def look_key(strength: float) -> str:
    """A stable name part for files graded with this strength."""
    return f"look{round(_key(strength) * 100):03d}"


def _key(strength: float) -> float:
    return round(min(max(strength, 0.0), MAX_LOOK_STRENGTH), 2)


@lru_cache(maxsize=8)
def _lut_filter(strength: float) -> ImageFilter.Color3DLUT:
    return ImageFilter.Color3DLUT(LUT_SIZE, _table(strength).flatten().tolist())


@lru_cache(maxsize=8)
def _table(strength: float) -> np.ndarray:
    axis = np.linspace(0.0, 1.0, LUT_SIZE)
    blue, green, red = np.meshgrid(axis, axis, axis, indexing="ij")  # red changes fastest
    return _look(np.stack([red, green, blue], -1).reshape(-1, 3), strength)


def _look(rgb: np.ndarray, strength: float) -> np.ndarray:
    # Gentle S-curve for depth and a soft roll-off so snow and glacier keep detail.
    y = rgb - (0.16 * strength / (2 * np.pi)) * np.sin(2 * np.pi * rgb)
    y = np.clip(y - 0.05 * strength * np.clip((y - 0.75) / 0.25, 0, 1) ** 2, 0, 1)
    hue, saturation, value = _rgb_to_hsv(y)
    vibrance = saturation * (1 - saturation)
    for centre, width, amount, value_change in HUE_ADJUSTMENTS:
        weight = _hue_weight(hue, centre, width)
        saturation = saturation + strength * amount * weight * vibrance
        value = value * (1 + strength * value_change * weight * saturation)
    graded: np.ndarray = np.clip(
        _hsv_to_rgb(hue, np.clip(saturation, 0, 1), np.clip(value, 0, 1)), 0, 1
    )
    return graded


def _hue_weight(hue: np.ndarray, centre: float, width: float) -> np.ndarray:
    distance = np.abs((hue - centre + 180) % 360 - 180)
    weight: np.ndarray = np.exp(-((distance / width) ** 2))
    return weight


def _rgb_to_hsv(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    red, green, blue = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    high, low = rgb.max(1), rgb.min(1)
    delta = high - low
    safe = np.where(delta == 0, 1, delta)
    hue = np.where(high == red, ((green - blue) / safe) % 6, 0.0)
    hue = np.where(high == green, (blue - red) / safe + 2, hue)
    hue = np.where(high == blue, (red - green) / safe + 4, hue)
    hue = np.where(delta == 0, 0, hue) * 60 % 360
    saturation = np.where(high == 0, 0, delta / np.where(high == 0, 1, high))
    return hue, saturation, high


def _hsv_to_rgb(hue: np.ndarray, saturation: np.ndarray, value: np.ndarray) -> np.ndarray:
    chroma = value * saturation
    second = chroma * (1 - np.abs((hue / 60) % 2 - 1))
    zero = np.zeros_like(hue)
    sector = (hue // 60).astype(int) % 6
    choices = [
        (chroma, second, zero),
        (second, chroma, zero),
        (zero, chroma, second),
        (zero, second, chroma),
        (second, zero, chroma),
        (chroma, zero, second),
    ]
    rgb = np.zeros(hue.shape + (3,))
    for index, channels in enumerate(choices):
        mask = sector == index
        rgb[mask] = np.stack([channel[mask] for channel in channels], -1)
    result: np.ndarray = rgb + (value - chroma)[:, None]
    return result
