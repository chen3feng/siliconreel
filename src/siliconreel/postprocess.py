"""Pixel-domain upscaling with Real-ESRGAN (ncnn + Vulkan).

Why not the backend's own latent upscaler: that only enlarges latents and does
not invent texture. Real-ESRGAN runs on pixels and restores detail, which is
what the reference article did after generating at low resolution.

Two hard-won constraints are encoded here:

* ``realesrgan-x4plus`` must run at ``-s 4``. On this ncnn build ``-s 2`` and
  ``-s 3`` emit a misassembled tile mosaic, so we always upscale 4x and let
  Lanczos bring it down to the requested 2x.
* The binary resolves its ``models/`` directory relative to its own location,
  so it is launched with ``cwd`` set to its parent directory.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from siliconreel.adapters.base import env_int, env_path, env_str
from siliconreel.host import Platform, current_platform, subprocess_creation_flags
from siliconreel.media import probe_video

#: A runner takes an argv list plus an optional working directory.
Runner = Callable[[Sequence[str], Path | None], None]
LogSink = Callable[[str], None]


@dataclass(slots=True, frozen=True)
class UpscaleConfig:
    """Where the upscaler lives and how it encodes."""

    binary: Path = Path("realesrgan-ncnn-vulkan")
    model: str = "realesrgan-x4plus"
    scale: int = 4
    tile: int = 0
    bitrate: int = 20_000_000
    ffmpeg: str = "ffmpeg"

    @classmethod
    def from_env(cls) -> UpscaleConfig:
        return cls(
            binary=env_path("SILICONREEL_ESRGAN", Path("realesrgan-ncnn-vulkan")),
            model=env_str("SILICONREEL_ESRGAN_MODEL", "realesrgan-x4plus"),
            scale=env_int("SILICONREEL_ESRGAN_SCALE", 4),
            tile=env_int("SILICONREEL_ESRGAN_TILE", 0),
            bitrate=env_int("SILICONREEL_ESRGAN_BITRATE", 20_000_000),
            ffmpeg=env_str("SILICONREEL_FFMPEG", "ffmpeg"),
        )

    def binary_issue(self) -> str | None:
        """Return a reason the binary is unusable, or ``None``."""
        candidate = self.binary.expanduser()
        if candidate.is_absolute():
            if not (candidate.exists() and candidate.is_file()):
                return f"{candidate} does not exist"
        elif shutil.which(str(candidate)) is None:
            return f"{candidate} is not on PATH"
        return None


def upscale_video(
    source: Path,
    destination: Path,
    *,
    factor: int = 2,
    config: UpscaleConfig | None = None,
    runner: Runner | None = None,
    log: LogSink | None = None,
) -> Path:
    """Upscale ``source`` to ``factor`` times its size and write ``destination``.

    Raises :class:`RuntimeError` when the tool is missing or a step fails.
    """
    if factor < 1:
        raise ValueError("factor must be >= 1")
    settings = config or UpscaleConfig.from_env()
    reason = settings.binary_issue()
    if reason is not None:
        raise RuntimeError(f"upscaler unavailable: {reason}")

    execute = runner or _run
    emit = log or (lambda _message: None)
    info = probe_video(source)
    target_width = _even(info.width * factor)
    target_height = _even(info.height * factor)

    with tempfile.TemporaryDirectory(prefix="siliconreel-sr-") as tmp:
        workspace = Path(tmp)
        frames_in = workspace / "in"
        frames_out = workspace / "out"
        frames_in.mkdir()
        frames_out.mkdir()

        emit(f"extracting {info.frames} frames")
        execute(
            [
                settings.ffmpeg,
                "-v",
                "error",
                "-i",
                str(source),
                "-fps_mode",
                "passthrough",
                str(frames_in / "%08d.png"),
            ],
            None,
        )

        binary = settings.binary.expanduser()
        emit(f"upscaling {settings.scale}x with {settings.model}")
        execute(
            [
                str(binary.resolve()),
                "-i",
                str(frames_in),
                "-o",
                str(frames_out),
                "-n",
                settings.model,
                "-s",
                str(settings.scale),
                "-t",
                str(settings.tile),
                "-f",
                "png",
            ],
            binary.resolve().parent,
        )

        emit(f"encoding {target_width}x{target_height}")
        execute(
            _encode_command(
                source, frames_out, destination, info.fps, target_width, target_height, settings
            ),
            None,
        )

    return destination


def _encode_command(
    source: Path,
    frames_dir: Path,
    destination: Path,
    fps: float,
    width: int,
    height: int,
    config: UpscaleConfig,
) -> list[str]:
    rate = f"{fps:.6f}" if fps > 0 else "24"
    command = [
        config.ffmpeg,
        "-v",
        "error",
        "-y",
        "-framerate",
        rate,
        "-i",
        str(frames_dir / "%08d.png"),
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-map",
        "1:a?",
        "-c:a",
        "copy",
        "-vf",
        f"scale={width}:{height}:flags=lanczos",
    ]
    if current_platform() is Platform.MACOS:
        command += ["-c:v", "h264_videotoolbox", "-b:v", str(config.bitrate)]
    else:
        # libx264 is the portable fallback; Windows builds of ffmpeg ship it.
        command += ["-c:v", "libx264", "-preset", "medium", "-crf", "18"]
    command += ["-pix_fmt", "yuv420p", str(destination)]
    return command


def _even(value: int) -> int:
    return value if value % 2 == 0 else value + 1


def _run(command: Sequence[str], cwd: Path | None) -> None:
    completed = subprocess.run(
        list(command),
        cwd=None if cwd is None else str(cwd),
        capture_output=True,
        text=True,
        check=False,
        creationflags=subprocess_creation_flags(),
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise RuntimeError(f"{command[0]} failed ({completed.returncode}): {detail}")
