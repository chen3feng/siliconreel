"""Preflight: refuse impossible jobs before spending GPU time.

Every check returns a localisable :class:`~siliconreel.models.Issue` instead of
raising, so the API can show the user *all* problems at once. Errors block the
job; warnings only annotate it.

The environment is injected rather than read directly, which keeps the checks
deterministic in tests and makes the Windows port a matter of supplying a
different probe.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from siliconreel.adapters.base import ModelAdapter
from siliconreel.host import (
    Platform,
    available_memory_gb,
    current_platform,
    free_disk_gb,
    on_battery,
    total_memory_gb,
)
from siliconreel.models import (
    GenerationRequest,
    Issue,
    Mode,
    ModelSpec,
    Severity,
)
from siliconreel.models import (
    make_issue as issue,
)

MAX_PROMPT_LENGTH = 4000
MIN_STEPS = 1
MAX_STEPS = 100
MAX_SEED = 2**32 - 1


@dataclass(slots=True, frozen=True)
class Environment:
    """Snapshot of machine resources relevant to a render.

    ``total_memory_gb`` is the hard ceiling and decides whether a job is
    impossible. ``available_memory_gb`` is advisory: macOS reports reclaimable
    cache as unavailable, and H3 streams weights, so a machine with 48 GB of
    RAM runs a 49 GB peak job fine.
    """

    free_disk_gb: float
    available_memory_gb: float
    on_battery: bool | None
    platform: Platform
    total_memory_gb: float = 0.0


def probe_environment(disk_root: Path) -> Environment:
    """Read the live environment. Called once per job."""
    return Environment(
        free_disk_gb=free_disk_gb(disk_root),
        available_memory_gb=available_memory_gb(),
        on_battery=on_battery(),
        platform=current_platform(),
        total_memory_gb=total_memory_gb(),
    )


class Preflight:
    """Validate a request against a model spec and the current machine."""

    def __init__(
        self,
        adapters: Mapping[str, ModelAdapter],
        *,
        disk_root: Path,
        env_probe: Callable[[Path], Environment] = probe_environment,
    ) -> None:
        self._adapters = adapters
        self._disk_root = disk_root
        self._env_probe = env_probe

    def check(self, request: GenerationRequest) -> list[Issue]:
        """Return every finding, blocking ones first in a stable order."""
        adapter = self._adapters.get(request.model)
        if adapter is None:
            return [issue("unknown_model", "issue.unknown_model", model=request.model)]

        spec = adapter.spec()
        issues: list[Issue] = []

        if not spec.supports(request.mode):
            issues.append(
                issue(
                    "unsupported_mode",
                    "issue.unsupported_mode",
                    model=spec.display_name,
                    mode=request.mode.value,
                )
            )

        env = self._env_probe(self._disk_root)
        if env.platform not in spec.platforms:
            required = ", ".join(sorted(platform.value for platform in spec.platforms))
            issues.append(
                issue(
                    "unsupported_platform",
                    "issue.unsupported_platform",
                    model=spec.display_name,
                    required=required,
                    current=env.platform.value,
                )
            )

        issues.extend(self._check_request(request, spec))
        issues.extend(
            self._check_environment(
                env,
                spec.display_name,
                spec.min_free_disk_gb,
                spec.mem_peak_gb,
            )
        )
        issues.extend(adapter.environment_issues())
        return issues

    def _check_request(self, request: GenerationRequest, spec: ModelSpec) -> list[Issue]:
        issues: list[Issue] = []

        prompt = request.prompt.strip()
        if not prompt:
            issues.append(issue("empty_prompt", "issue.empty_prompt"))
        elif len(prompt) > MAX_PROMPT_LENGTH:
            issues.append(
                issue(
                    "prompt_too_long",
                    "issue.prompt_too_long",
                    length=len(prompt),
                    limit=MAX_PROMPT_LENGTH,
                )
            )

        if not spec.min_frames <= request.frames <= spec.max_frames:
            issues.append(
                issue(
                    "frames_range",
                    "issue.frames_range",
                    min=spec.min_frames,
                    max=spec.max_frames,
                    frames=request.frames,
                )
            )
        elif not spec.frames_valid(request.frames):
            issues.append(
                issue(
                    "frames_rule",
                    "issue.frames_rule",
                    model=spec.display_name,
                    rule=spec.frame_rule,
                    frames=request.frames,
                )
            )

        if not spec.dimensions_valid(request.width, request.height):
            if request.width % spec.dim_align != 0 or request.height % spec.dim_align != 0:
                issues.append(
                    issue(
                        "dim_align",
                        "issue.dim_align",
                        align=spec.dim_align,
                        width=request.width,
                        height=request.height,
                    )
                )
            if request.width > spec.max_width or request.height > spec.max_height:
                issues.append(
                    issue(
                        "dim_range",
                        "issue.dim_range",
                        max_width=spec.max_width,
                        max_height=spec.max_height,
                        width=request.width,
                        height=request.height,
                    )
                )

        if not MIN_STEPS <= request.steps <= MAX_STEPS:
            issues.append(
                issue(
                    "steps_range",
                    "issue.steps_range",
                    min=MIN_STEPS,
                    max=MAX_STEPS,
                    steps=request.steps,
                )
            )
        if not 0 <= request.seed <= MAX_SEED:
            issues.append(
                issue(
                    "seed_range",
                    "issue.seed_range",
                    min=0,
                    max=MAX_SEED,
                    seed=request.seed,
                )
            )
        if request.upscale not in {1, 2}:
            issues.append(
                issue(
                    "upscale_unsupported",
                    "issue.upscale_unsupported",
                    factor=request.upscale,
                )
            )

        if request.mode is Mode.I2V:
            issues.extend(_check_image(request.image))

        return issues

    def _check_environment(
        self,
        env: Environment,
        display_name: str,
        required_disk_gb: float,
        required_mem_gb: float,
    ) -> list[Issue]:
        issues: list[Issue] = []
        if env.free_disk_gb < required_disk_gb:
            issues.append(
                issue(
                    "low_disk",
                    "issue.low_disk",
                    free_gb=round(env.free_disk_gb, 1),
                    required_gb=required_disk_gb,
                    model=display_name,
                )
            )
        # Use total memory when it is known: streaming weights mean a machine
        # with 48 GB runs a 49 GB peak job, and "available" under-reports on
        # macOS because reclaimable cache is counted as used.
        budget_gb = env.total_memory_gb or env.available_memory_gb
        if budget_gb and budget_gb < required_mem_gb * 0.6:
            issues.append(
                issue(
                    "low_memory",
                    "issue.low_memory",
                    available_gb=round(budget_gb, 1),
                    required_gb=required_mem_gb,
                    model=display_name,
                )
            )
        elif env.available_memory_gb and env.available_memory_gb < required_mem_gb:
            issues.append(
                issue(
                    "memory_tight",
                    "issue.memory_tight",
                    severity=Severity.WARNING,
                    available_gb=round(env.available_memory_gb, 1),
                    required_gb=required_mem_gb,
                    model=display_name,
                )
            )
        if env.on_battery:
            issues.append(issue("on_battery", "issue.on_battery", severity=Severity.WARNING))
        return issues


def _check_image(image: str | None) -> list[Issue]:
    if not image:
        return [issue("image_required", "issue.image_required")]
    path = Path(image).expanduser()
    if not path.exists():
        return [issue("missing_image", "issue.missing_image", path=str(path))]
    if not path.is_file():
        return [issue("image_unreadable", "issue.image_unreadable", path=str(path))]
    return []


def _step_of(rule: str) -> int:
    return int(rule.split("n", 1)[0])


def _offset_of(rule: str) -> int:
    return int(rule.split("+", 1)[1])
