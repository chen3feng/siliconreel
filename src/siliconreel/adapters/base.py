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

#: Fraction of a job attributed to each coarse stage. Denoising spans 0.10-0.90.
STAGE_BASE: dict[str, float] = {
    "loading": 0.02,
    "encoding": 0.05,
    "denoising": 0.10,
    "decoding": 0.93,
    "muxing": 0.97,
}

_STAGE_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("decoding", ("decod",)),
    ("muxing", ("saved to", "muxing", "save-video")),
    ("encoding", ("encoding prompt", "encode prompt")),
    ("denoising", ("denois",)),
    ("loading", ("loading",)),
)

_PERCENT = re.compile(r"(\d{1,3})\s*%")
_STEP = re.compile(r"(?<![\d.])(\d{1,4})\s*/\s*(\d{1,4})(?![\d.])")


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
        lowered = line.lower()
        stage_changed = False
        for stage, markers in _STAGE_MARKERS:
            if any(marker in lowered for marker in markers):
                if stage != self.stage:
                    self.stage = stage
                    self.fraction = max(self.fraction, STAGE_BASE[stage])
                    stage_changed = True
                break

        if not self.stage:
            return None

        percent = _PERCENT.search(line)
        if percent is not None:
            value = min(100, int(percent.group(1))) / 100.0
            if self.stage == "denoising":
                self.fraction = max(self.fraction, 0.10 + 0.80 * value)
            else:
                self.fraction = max(self.fraction, STAGE_BASE[self.stage])
            return Progress(self.fraction, f"stage.{self.stage}", line.strip())

        if self.stage == "denoising":
            step = _STEP.search(line)
            if step is not None:
                done, total = int(step.group(1)), int(step.group(2))
                if 0 < total <= 500 and done <= total:
                    self.fraction = max(self.fraction, 0.10 + 0.80 * done / total)
                    return Progress(self.fraction, "stage.denoising", line.strip())

        if stage_changed:
            return Progress(self.fraction, f"stage.{self.stage}", line.strip())
        return None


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
