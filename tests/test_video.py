"""HDR footage must be flagged: the colour look is an SDR LUT and would grade it wrongly."""

import subprocess
from pathlib import Path

import imageio_ffmpeg  # type: ignore[import-untyped]
import pytest

from hikepost.media.video import inspect_video

TAGS = {
    "sdr": "color_primaries=bt709:color_trc=bt709:colorspace=bt709",
    "hlg": "color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc",
    "pq": "color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc",
}


@pytest.mark.parametrize(("transfer", "hdr"), [("sdr", False), ("hlg", True), ("pq", True)])
def test_flags_hdr_video(tmp_path: Path, transfer: str, hdr: bool) -> None:
    path = tmp_path / f"{transfer}.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            *("-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:duration=1"),
            *("-vf", f"setparams={TAGS[transfer]}", "-c:v", "libx264", "-pix_fmt", "yuv420p10le"),
            str(path),
        ],
        check=True,
    )
    assert inspect_video(path).hdr is hdr
