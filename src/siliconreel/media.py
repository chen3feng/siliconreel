"""Probe media files with ffprobe.

Used by output verification: a backend that exits 0 has not necessarily written
a complete file. We have been bitten by a full disk silently truncating a clip
(57 frames written as 42), so the worker always counts real frames.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path


class MediaError(RuntimeError):
    """ffprobe could not read the file."""


@dataclass(slots=True, frozen=True)
class MediaInfo:
    """Measured properties of a video file."""

    width: int
    height: int
    frames: int
    duration_s: float
    size_bytes: int
    fps: float

    @property
    def resolution(self) -> str:
        return f"{self.width}x{self.height}"


def probe_video(
    path: Path,
    *,
    ffprobe: str = "ffprobe",
    timeout: float = 120.0,
) -> MediaInfo:
    """Count real frames and read dimensions.

    ``-count_frames`` decodes every frame, which is the only reliable count for
    containers that do not store ``nb_frames``. It costs a few seconds on a
    two-second clip and is worth it.
    """
    if not path.exists():
        raise MediaError(f"file does not exist: {path}")
    command = [
        ffprobe,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-count_frames",
        "-show_entries",
        "stream=width,height,nb_read_frames,r_frame_rate,duration",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(path),
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise MediaError(f"ffprobe failed: {error}") from error
    if completed.returncode != 0:
        raise MediaError(completed.stderr.strip() or "ffprobe returned a non-zero exit code")

    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise MediaError(f"ffprobe returned invalid JSON: {error}") from error

    streams = payload.get("streams") or []
    if not streams:
        raise MediaError("no video stream found")
    stream = streams[0]
    container = payload.get("format") or {}

    fps = _parse_rate(stream.get("r_frame_rate"))
    duration = _parse_float(stream.get("duration")) or _parse_float(container.get("duration"))
    return MediaInfo(
        width=int(stream.get("width") or 0),
        height=int(stream.get("height") or 0),
        frames=int(stream.get("nb_read_frames") or 0),
        duration_s=duration,
        size_bytes=path.stat().st_size,
        fps=fps,
    )


def _parse_rate(value: object) -> float:
    if not isinstance(value, str) or not value:
        return 0.0
    if "/" in value:
        numerator, _, denominator = value.partition("/")
        try:
            divisor = float(denominator)
            return float(numerator) / divisor if divisor else 0.0
        except ValueError:
            return 0.0
    return _parse_float(value)


def _parse_float(value: object) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
