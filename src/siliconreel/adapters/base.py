"""The contract every generation backend implements.

A backend is a :class:`ModelAdapter`. Adding Windows support later means adding
an adapter whose ``spec().platforms`` includes ``Platform.WINDOWS``; the queue,
store, API and post-processing layers do not change.

The base class supplies the two pieces that are identical across backends:
tolerant progress parsing (every backend prints tqdm-style lines) and output
verification through ffprobe.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from siliconreel.host import resolve_executable
from siliconreel.media import MediaError, probe_video
from siliconreel.models import (
    GenerationRequest,
    Issue,
    ModelSpec,
    Progress,
    Severity,
    make_issue,
)

#: Fraction of a job attributed to each coarse stage, and how much of the bar
#: that stage may fill: ``(floor, span)``. Denoising owns 0.10-0.90.
STAGE_RANGE: dict[str, tuple[float, float]] = {
    "loading": (0.02, 0.03),
    "encoding": (0.05, 0.05),
    "denoising": (0.10, 0.80),
    "decoding": (0.93, 0.04),
    "muxing": (0.97, 0.02),
}

#: vpipe's explicit progress line: ``[PROGRESS] 10% of 'denoise' completed``.
_PROGRESS_LINE = re.compile(r"\[PROGRESS\]\s+(\d{1,3})%\s+of\s+'([^']+)'", re.IGNORECASE)

#: A stage banner starts with the stage name, optionally after ``[``.
#: Substring matching is not enough: vpipe prints ``AudioVaeDecodeStage`` and
#: ``'vae-decode'`` in setup lines long before decoding starts.
_STAGE_BANNER = re.compile(
    r"^\[?(loading|encoding|denoising|decoding|muxing)\b|^saved to\b",
    re.IGNORECASE,
)

_PERCENT = re.compile(r"(\d{1,3})\s*%")
_STEP = re.compile(r"(?<![\d.])(\d{1,4})\s*/\s*(\d{1,4})(?![\d.])")


def _stage_for_name(name: str) -> str | None:
    """Map a backend's stage label (``denoise``, ``vae decode``) to ours."""
    lowered = name.strip().lower()
    for stage, stems in (
        ("denoising", ("denois",)),
        ("decoding", ("decod",)),
        ("encoding", ("encod",)),
        ("muxing", ("mux", "sav")),
        ("loading", ("load",)),
    ):
        if any(stem in lowered for stem in stems):
            return stage
    return None


def _scaled(stage: str, percent: float) -> float:
    floor, span = STAGE_RANGE[stage]
    return floor + span * percent


@dataclass(slots=True)
class RunContext:
    """Paths a backend needs when building its command line."""

    output_path: Path
    work_dir: Path


@dataclass(slots=True)
class ProgressState:
    """Mutable parser state for one job's log stream.

    Backends emit interleaved stage banners and tqdm bars. We remember the
    current stage and never let the reported fraction move backwards, so a
    stray ``0%`` from a second denoising pass cannot reset the progress bar.
    """

    stage: str = ""
    fraction: float = 0.0

    def advance(self, line: str) -> Progress | None:
        explicit = _PROGRESS_LINE.search(line)
        if explicit is not None:
            stage = _stage_for_name(explicit.group(2))
            if stage is None:
                return None
            self._enter(stage)
            value = min(100, int(explicit.group(1))) / 100.0
            self.fraction = max(self.fraction, _scaled(stage, value))
            return Progress(self.fraction, f"stage.{stage}", line.strip())

        banner = _STAGE_BANNER.match(line)
        stage_changed = False
        if banner is not None:
            stage = _stage_for_name(banner.group(0))
            if stage is not None and stage != self.stage:
                self._enter(stage)
                stage_changed = True

        if not self.stage:
            return None

        percent = _PERCENT.search(line)
        if percent is not None:
            value = min(100, int(percent.group(1))) / 100.0
            self.fraction = max(self.fraction, _scaled(self.stage, value))
            return Progress(self.fraction, f"stage.{self.stage}", line.strip())

        if self.stage == "denoising":
            step = _STEP.search(line)
            if step is not None:
                done, total = int(step.group(1)), int(step.group(2))
                if 0 < total <= 500 and done <= total:
                    self.fraction = max(self.fraction, _scaled("denoising", done / total))
                    return Progress(self.fraction, "stage.denoising", line.strip())

        if stage_changed:
            return Progress(self.fraction, f"stage.{self.stage}", line.strip())
        return None

    def _enter(self, stage: str) -> None:
        self.stage = stage
        self.fraction = max(self.fraction, STAGE_RANGE[stage][0])


class ModelAdapter(Protocol):
    """What the worker needs from a generation backend."""

    def spec(self) -> ModelSpec:
        """Static capabilities: frame grid, dimension alignment, resources."""
        ...

    def environment_issues(self) -> list[Issue]:
        """Missing binaries or weights on this machine, as blocking issues."""
        ...

    def build_command(self, request: GenerationRequest, context: RunContext) -> list[str]:
        """Full argv for one render, output included."""
        ...

    def working_directory(self) -> Path | None:
        """Where the backend must run, or ``None`` for the job's work dir."""
        ...

    def parse_progress(self, line: str) -> Progress | None:
        """Translate one stdout line into a progress update, if it is one."""
        ...

    def verify_output(self, path: Path, request: GenerationRequest) -> list[Issue]:
        """Check the file the backend claims to have written."""
        ...


class BaseAdapter:
    """Shared progress parsing and output verification."""

    ffprobe: str = "ffprobe"

    def __init__(self) -> None:
        self._progress = ProgressState()

    def parse_progress(self, line: str) -> Progress | None:
        return self._progress.advance(line)

    def reset_progress(self) -> None:
        """Forget the previous job's fraction.

        Adapters are long-lived and the parser never lets the bar move
        backwards, so without this the second job would start at whatever the
        first one finished at.
        """
        self._progress = ProgressState()

    def working_directory(self) -> Path | None:
        """Most backends are happy in the job's scratch directory."""
        return None

    def verify_output(self, path: Path, request: GenerationRequest) -> list[Issue]:
        return verify_video(path, request.frames, ffprobe=self.ffprobe)


def verify_video(
    path: Path,
    expected_frames: int,
    *,
    ffprobe: str = "ffprobe",
) -> list[Issue]:
    """Fail loudly on a missing or truncated file.

    Backends have exited 0 after a full disk silently dropped frames, so the
    frame count is always compared against the request.
    """
    if not path.exists() or path.stat().st_size == 0:
        return [make_issue("output_missing", "issue.output_missing", path=str(path))]
    try:
        info = probe_video(path, ffprobe=ffprobe)
    except MediaError as error:
        return [
            make_issue(
                "output_missing",
                "issue.output_missing",
                path=f"{path} ({error})",
            )
        ]
    if expected_frames > 0 and info.frames != expected_frames:
        return [
            make_issue(
                "frame_count_mismatch",
                "issue.frame_count_mismatch",
                severity=Severity.ERROR,
                expected=expected_frames,
                actual=info.frames,
            )
        ]
    return []


def executable_issue(value: str, *, env_var: str) -> Issue | None:
    """Blocking issue when ``value`` cannot be run.

    Accepts either a bare command name resolved through ``PATH`` or an absolute
    path, which is what the config allows on both macOS and Windows.
    """
    candidate = Path(value).expanduser()
    if candidate.is_absolute():
        found = candidate.exists() and candidate.is_file()
    else:
        found = resolve_executable(value) is not None
    if found:
        return None
    return make_issue(
        "missing_binary",
        "issue.missing_binary",
        binary=value,
        env=env_var,
    )


def path_issue(path: Path, *, env_var: str) -> Issue | None:
    """Blocking issue when a model path does not exist."""
    resolved = path.expanduser()
    if resolved.exists():
        return None
    return make_issue(
        "missing_model",
        "issue.missing_model",
        path=f"{resolved} ({env_var})",
    )


def env_path(name: str, default: Path) -> Path:
    """Read a path from the environment, expanding ``~``."""
    raw = os.environ.get(name)
    return Path(raw).expanduser() if raw else default


def env_str(name: str, default: str) -> str:
    raw = os.environ.get(name)
    return raw if raw else default


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    try:
        return float(raw) if raw else default
    except ValueError:
        return default
