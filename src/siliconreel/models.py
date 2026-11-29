"""Domain types shared by adapters, the worker, the store and the HTTP API.

Nothing here imports a backend. That keeps the domain testable without model
weights and makes the Windows port a matter of adding an adapter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from siliconreel.host import Platform


class JobStatus(StrEnum):
    """Lifecycle of a generation job.

    ``BLOCKED`` means preflight refused the job before any GPU time was spent;
    it is retryable after the user fixes the environment. ``INTERRUPTED`` is
    written on startup for jobs that were running when the process died.
    """

    QUEUED = "queued"
    PREFLIGHT = "preflight"
    RUNNING = "running"
    POSTPROCESS = "postprocess"
    DONE = "done"
    FAILED = "failed"
    BLOCKED = "blocked"
    INTERRUPTED = "interrupted"

    @property
    def terminal(self) -> bool:
        """Whether the job will not change state without user action."""
        return self in {
            JobStatus.DONE,
            JobStatus.FAILED,
            JobStatus.BLOCKED,
            JobStatus.INTERRUPTED,
        }


class Mode(StrEnum):
    """Text-to-video or image-to-video."""

    T2V = "t2v"
    I2V = "i2v"


class Severity(StrEnum):
    """How a preflight finding affects the job."""

    ERROR = "error"
    WARNING = "warning"


@dataclass(slots=True, frozen=True)
class Issue:
    """A localisable finding from preflight or output verification.

    ``message_key`` points into the locale catalogs; ``params`` fills its
    placeholders. Storing keys rather than sentences is what lets the API
    render the same job in English or Chinese without re-running anything.
    """

    code: str
    severity: Severity
    message_key: str
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def blocking(self) -> bool:
        return self.severity is Severity.ERROR

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "message_key": self.message_key,
            "params": dict(self.params),
        }


def make_issue(
    code: str,
    message_key: str,
    *,
    severity: Severity = Severity.ERROR,
    **params: object,
) -> Issue:
    """Build an :class:`Issue` without repeating the keyword boilerplate."""
    return Issue(code=code, severity=severity, message_key=message_key, params=params)


@dataclass(slots=True, frozen=True)
class ModelSpec:
    """Static capabilities of a backend, used by preflight and the UI.

    The frame and dimension rules are not cosmetic: H3 silently snaps frames to
    ``17n+5``, LTX two-stage snaps dimensions to multiples of 64, and Wan needs
    ``4n+1`` frames. Encoding the rule here lets preflight reject a job with an
    explanation instead of letting the backend produce something else.
    """

    key: str
    display_name: str
    modes: frozenset[Mode]
    platforms: frozenset[Platform]
    mem_peak_gb: float
    min_free_disk_gb: float
    frame_step: int
    frame_offset: int
    min_frames: int
    max_frames: int
    dim_align: int
    max_width: int
    max_height: int
    est_sec_per_frame: float

    @property
    def frame_rule(self) -> str:
        """Human-readable frame rule, e.g. ``17n+5``."""
        return f"{self.frame_step}n+{self.frame_offset}"

    def frames_valid(self, frames: int) -> bool:
        return (
            self.min_frames <= frames <= self.max_frames
            and (frames - self.frame_offset) % self.frame_step == 0
        )

    def dimensions_valid(self, width: int, height: int) -> bool:
        return (
            width > 0
            and height > 0
            and width <= self.max_width
            and height <= self.max_height
            and width % self.dim_align == 0
            and height % self.dim_align == 0
        )

    def supports(self, mode: Mode) -> bool:
        return mode in self.modes


@dataclass(slots=True)
class GenerationRequest:
    """Everything needed to run one job.

    ``upscale`` is a post-processing step, not a backend feature: ``1`` leaves
    the clip alone, ``2`` runs Real-ESRGAN at 4x and Lanczos-downscales to 2x.
    """

    model: str
    mode: Mode
    prompt: str
    width: int = 832
    height: int = 480
    frames: int = 56
    steps: int = 16
    seed: int = 6
    negative_prompt: str = ""
    image: str | None = None
    upscale: int = 1
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "mode": self.mode.value,
            "prompt": self.prompt,
            "width": self.width,
            "height": self.height,
            "frames": self.frames,
            "steps": self.steps,
            "seed": self.seed,
            "negative_prompt": self.negative_prompt,
            "image": self.image,
            "upscale": self.upscale,
            "extra": dict(self.extra),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GenerationRequest:
        return cls(
            model=str(data["model"]),
            mode=Mode(str(data["mode"])),
            prompt=str(data.get("prompt", "")),
            width=int(data.get("width", 832)),
            height=int(data.get("height", 480)),
            frames=int(data.get("frames", 56)),
            steps=int(data.get("steps", 16)),
            seed=int(data.get("seed", 6)),
            negative_prompt=str(data.get("negative_prompt", "")),
            image=data.get("image"),
            upscale=int(data.get("upscale", 1)),
            extra=dict(data.get("extra", {})),
        )


@dataclass(slots=True)
class Job:
    """A persisted unit of work."""

    id: str
    request: GenerationRequest
    status: JobStatus
    created_at: float
    updated_at: float
    started_at: float | None = None
    finished_at: float | None = None
    progress: float = 0.0
    stage_key: str = ""
    output_path: str | None = None
    error_key: str | None = None
    error_detail: str | None = None
    attempts: int = 0

    @property
    def terminal(self) -> bool:
        return self.status.terminal

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "request": self.request.to_dict(),
            "status": self.status.value,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "progress": self.progress,
            "stage_key": self.stage_key,
            "output_path": self.output_path,
            "error_key": self.error_key,
            "error_detail": self.error_detail,
            "attempts": self.attempts,
        }


@dataclass(slots=True, frozen=True)
class Asset:
    """A media file produced by a job, with measured metadata."""

    id: str
    job_id: str
    kind: str
    path: str
    width: int
    height: int
    frames: int
    duration_s: float
    size_bytes: int
    created_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "job_id": self.job_id,
            "kind": self.kind,
            "path": self.path,
            "width": self.width,
            "height": self.height,
            "frames": self.frames,
            "duration_s": self.duration_s,
            "size_bytes": self.size_bytes,
            "created_at": self.created_at,
        }


@dataclass(slots=True, frozen=True)
class Progress:
    """One parsed progress update from a backend's stdout."""

    fraction: float
    stage_key: str
    detail: str = ""
