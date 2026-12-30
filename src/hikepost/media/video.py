import logging
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import imageio_ffmpeg  # type: ignore[import-untyped]
import numpy as np
from PIL import Image

# Instagram carousel videos: H.264/AAC in MP4, 3–60 s, 23–60 fps.
MIN_DURATION_SECONDS = 3.0
MAX_DURATION_SECONDS = 60.0
FRAME_RATE = 30
FFMPEG_TIMEOUT_SECONDS = 600
PREVIEW_FRAMES = 4
# Rotated phone videos make imageio-ffmpeg log a harmless size mismatch.
logging.getLogger("imageio_ffmpeg").setLevel(logging.ERROR)
H264_OUTPUT = (
    "-c:v",
    "libx264",
    "-profile:v",
    "high",
    "-preset",
    "medium",
    "-crf",
    "20",
    "-maxrate",
    "8M",
    "-bufsize",
    "16M",
    "-map_metadata",
    "-1",
    "-movflags",
    "+faststart",
)
# Reels: Instagram takes at most 25 Mbit/s and 1920 pixels in width.
REEL_SIZE = (1080, 1920)
MAX_REEL_SECONDS = 900.0
H264_REEL = (
    "-c:v",
    "libx264",
    "-profile:v",
    "high",
    "-preset",
    "medium",
    "-crf",
    "17",
    "-maxrate",
    "20M",
    "-bufsize",
    "20M",
    "-map_metadata",
    "-1",
    "-movflags",
    "+faststart",
)
# Source clips for a video editor: visually lossless, without the slide upload's bitrate cap.
H264_MASTER = (
    "-c:v",
    "libx264",
    "-profile:v",
    "high",
    "-preset",
    "medium",
    "-crf",
    "16",
    "-map_metadata",
    "-1",
    "-movflags",
    "+faststart",
)
# Transfer curves of HDR video: HLG (iPhone HDR, Dolby Vision 8.4) and PQ (HDR10).
HDR_TRANSFERS = ("arib-std-b67", "smpte2084")
VIDEO_STREAM_PATTERN = re.compile(r"Stream #\S+.*?: Video: (.*)")
BLACK_PATTERN = re.compile(r"black_start:(\d+(?:\.\d+)?) black_end:(\d+(?:\.\d+)?)")


class VideoError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class VideoDetails:
    width: int
    height: int
    duration_seconds: float
    has_audio: bool
    # The colour look is an SDR LUT; graded HDR footage comes out with wrong colours.
    hdr: bool


def inspect_video(path: Path) -> VideoDetails:
    frames = imageio_ffmpeg.read_frames(str(path))
    try:
        meta = next(frames)
    except (OSError, RuntimeError, StopIteration) as error:
        raise VideoError(f"Cannot read video: {path.name}") from error
    finally:
        frames.close()
    width, height = meta.get("size") or (0, 0)
    duration = float(meta.get("duration") or 0)
    if width <= 0 or height <= 0 or duration <= 0:
        raise VideoError(f"Video has no picture: {path.name}")
    return VideoDetails(
        width=int(width),
        height=int(height),
        duration_seconds=duration,
        has_audio=bool(meta.get("audio_codec")),
        hdr=_is_hdr(path),
    )


def normalize_video(source: Path, destination: Path, size: tuple[int, int], fit: bool) -> float:
    """Encode a 4:5 H.264/AAC slide video and return its duration.

    `fit` keeps the whole picture on a blurred backdrop (for route videos whose figures sit at
    the edges); otherwise the picture is cropped to fill. Trailing black frames are dropped.
    """
    details = inspect_video(source)
    duration = min(_content_end(source, details.duration_seconds), MAX_DURATION_SECONDS)
    if duration < MIN_DURATION_SECONDS:
        raise VideoError(f"Video is shorter than {MIN_DURATION_SECONDS:.0f} s: {source.name}")
    width, height = size
    fill = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
    if fit:
        picture = (
            f"[0:v]split[bg][fg];[bg]{fill},boxblur=24:2[bg];"
            f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2"
        )
    else:
        picture = f"[0:v]{fill}"
    picture += f",fps={FRAME_RATE},format=yuv420p,setsar=1[v]"
    inputs = ["-i", str(source)]
    audio = ["-map", "0:a:0"]
    if not details.has_audio:
        inputs += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
        audio = ["-map", "1:a:0"]
    destination.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            *inputs,
            "-filter_complex",
            picture,
            "-map",
            "[v]",
            *audio,
            "-t",
            f"{duration:.3f}",
            *H264_OUTPUT,
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-ar",
            "48000",
            "-ac",
            "2",
            str(destination),
        ]
    )
    destination.chmod(0o600)
    return duration


def check_reel(source: Path) -> None:
    """Reject what Instagram would refuse or show with bars or wrong colours."""
    details = inspect_video(source)
    if not MIN_DURATION_SECONDS <= details.duration_seconds <= MAX_REEL_SECONDS:
        raise VideoError(f"A reel lasts 3 s to 15 min: {source.name}")
    width, height = REEL_SIZE
    if abs(details.width / details.height - width / height) > 0.01:
        raise VideoError(f"A reel needs 9:16: {source.name}")
    if details.hdr:
        raise VideoError(f"Export the reel in SDR: {source.name}")


def encode_reel(source: Path, destination: Path) -> None:
    """Bring an editor's export within Instagram's limits; length and frame rate stay."""
    width, height = REEL_SIZE
    _run(
        [
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-vf",
            f"scale={width}:{height}:flags=lanczos:out_range=tv,format=yuv420p,setsar=1",
            *H264_REEL,
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(destination),
        ]
    )
    destination.chmod(0o600)


def grade_video(
    source: Path, destination: Path, cube: Path, encoding: tuple[str, ...] = H264_OUTPUT
) -> None:
    """Apply a .cube colour LUT to a video; audio is copied."""
    escaped = str(cube).replace("\\", "\\\\").replace("'", "\\'").replace(":", "\\:")
    destination.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            "-i",
            str(source),
            "-vf",
            f"lut3d=file='{escaped}',format=yuv420p",
            *encoding,
            "-c:a",
            "copy",
            str(destination),
        ]
    )
    destination.chmod(0o600)


def write_poster(source: Path, destination: Path, at_seconds: float) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            "-ss",
            f"{at_seconds:.3f}",
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            "-map_metadata",
            "-1",
            str(destination),
        ]
    )
    destination.chmod(0o600)


def write_video_preview(source: Path, destination: Path, duration: float, max_side: int) -> None:
    """A strip of frames across the video, so a reviewer or model sees its course."""
    frame_height = max_side // 2
    with tempfile.TemporaryDirectory() as directory:
        frames: list[Image.Image] = []
        for index in range(PREVIEW_FRAMES):
            path = Path(directory) / f"{index}.jpg"
            write_poster(source, path, duration * (index + 0.5) / PREVIEW_FRAMES)
            with Image.open(path) as still:
                image = still.convert("RGB")
            image.thumbnail((max_side, frame_height), Image.Resampling.LANCZOS)
            frames.append(image)
    strip = Image.new("RGB", (sum(frame.width for frame in frames), frame_height), "black")
    left = 0
    for frame in frames:
        strip.paste(frame, (left, 0))
        left += frame.width
    strip.thumbnail((max_side * 2, max_side), Image.Resampling.LANCZOS)
    destination.parent.mkdir(parents=True, exist_ok=True)
    strip.save(destination, format="JPEG", quality=85, optimize=True)
    destination.chmod(0o600)


def read_audio(path: Path, sample_rate: int) -> np.ndarray:
    """The audio of a video or audio file as mono float32 samples."""
    raw = _decode(path, ["-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "f32le"])
    if not raw:
        raise VideoError(f"No audio in {path.name}")
    return np.frombuffer(raw, np.float32)


def read_frames(path: Path, frame_rate: int, size: tuple[int, int]) -> np.ndarray:
    """RGB frames `1 / frame_rate` apart, each as shown at its time, fitted into `size` on black."""
    width, height = size
    # Rounding up assigns a time the last picture at or before it, not the next one.
    fitted = (
        f"fps={frame_rate}:round=up,"
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:-1:-1"
    )
    raw = _decode(path, ["-an", "-vf", fitted, "-pix_fmt", "rgb24", "-f", "rawvideo"])
    if not raw:
        raise VideoError(f"No picture in {path.name}")
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3)


def black_segments(source: Path, min_seconds: float) -> list[tuple[float, float]]:
    """Start and end of every black passage of at least `min_seconds`."""
    detect = f"blackdetect=d={min_seconds}:pix_th=0.10"
    log = _run(["-i", str(source), "-vf", detect, "-an", "-f", "null", "-"])
    return [(float(start), float(end)) for start, end in BLACK_PATTERN.findall(log)]


def _decode(path: Path, options: list[str]) -> bytes:
    """Raw samples of a file; empty when it has no such stream."""
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        *("-hide_banner", "-nostdin", "-loglevel", "error", "-i", str(path)),
        *(*options, "-"),
    ]
    try:
        completed = subprocess.run(
            command, capture_output=True, timeout=FFMPEG_TIMEOUT_SECONDS, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise VideoError("ffmpeg could not run") from error
    return completed.stdout if completed.returncode == 0 else b""


def _is_hdr(path: Path) -> bool:
    log = _run(["-i", str(path), "-map", "0:v:0", "-frames:v", "0", "-f", "null", "-"])
    stream = VIDEO_STREAM_PATTERN.search(log)
    return stream is not None and any(transfer in stream.group(1) for transfer in HDR_TRANSFERS)


def _content_end(source: Path, duration: float) -> float:
    """End of the video without a trailing black segment (e.g. an app's logo outro)."""
    segments = black_segments(source, 0.5)
    if segments and segments[-1][1] >= duration - 0.2:
        return segments[-1][0]
    return duration


def _run(arguments: list[str]) -> str:
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", *arguments]
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, timeout=FFMPEG_TIMEOUT_SECONDS, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise VideoError("ffmpeg could not run") from error
    if completed.returncode != 0:
        last_line = (completed.stderr.strip().splitlines() or ["no details"])[-1]
        raise VideoError(f"ffmpeg failed: {last_line[:200]}")
    return completed.stderr
