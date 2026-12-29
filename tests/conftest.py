import subprocess
from pathlib import Path

import imageio_ffmpeg  # type: ignore[import-untyped]
import pytest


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
