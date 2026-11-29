"""LTX-2.5 through the ``ltx-2-mlx`` CLI.

The distilled two-stage mode snaps width and height to multiples of 64, so a
requested 832x480 silently becomes 832x448. We encode that in the spec's
``dim_align`` and reject the odd size in preflight instead of shipping a
different resolution than the user asked for.

Speed is the reason this backend exists: about 2 minutes for 57 frames versus
17 minutes for H3.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from siliconreel.adapters.base import (
    BaseAdapter,
    RunContext,
    env_int,
    env_path,
    env_str,
    executable_issue,
    path_issue,
)
from siliconreel.host import Platform
from siliconreel.models import GenerationRequest, Issue, Mode, ModelSpec

DEFAULT_MODEL = Path("~/Models/ltx-2.5-mlx-q4")
DEFAULT_FPS = 24


@dataclass(slots=True, frozen=True)
class LTXConfig:
    """Where the CLI and weights live."""

    executable: str = "ltx-2-mlx"
    model: Path = DEFAULT_MODEL
    frame_rate: int = DEFAULT_FPS

    @classmethod
    def from_env(cls) -> LTXConfig:
        return cls(
            executable=env_str("SILICONREEL_LTX", "ltx-2-mlx"),
            model=env_path("SILICONREEL_LTX_MODEL", DEFAULT_MODEL),
            frame_rate=env_int("SILICONREEL_LTX_FPS", DEFAULT_FPS),
        )


SPEC = ModelSpec(
    key="ltx",
    display_name="LTX-2.5",
    modes=frozenset({Mode.T2V}),
    platforms=frozenset({Platform.MACOS}),
    mem_peak_gb=20.0,
    min_free_disk_gb=8.0,
    # 8n+1 frames at 24 fps: 57 is 2.4 s, 121 is 5 s.
    frame_step=8,
    frame_offset=1,
    min_frames=9,
    max_frames=257,
    dim_align=64,
    max_width=1216,
    max_height=704,
    est_sec_per_frame=2.2,
)


class LTXAdapter(BaseAdapter):
    """Build ``ltx-2-mlx generate`` command lines."""

    def __init__(self, config: LTXConfig | None = None) -> None:
        super().__init__()
        self._config = config or LTXConfig.from_env()

    def spec(self) -> ModelSpec:
        return SPEC

    def environment_issues(self) -> list[Issue]:
        issues = [
            executable_issue(self._config.executable, env_var="SILICONREEL_LTX"),
            path_issue(self._config.model, env_var="SILICONREEL_LTX_MODEL"),
        ]
        return [item for item in issues if item is not None]

    def build_command(self, request: GenerationRequest, context: RunContext) -> list[str]:
        command = [
            self._config.executable,
            "generate",
            "--distilled",
            "--model",
            str(self._config.model.expanduser()),
            "--prompt",
            request.prompt,
            "--width",
            str(request.width),
            "--height",
            str(request.height),
            "--frames",
            str(request.frames),
            "--frame-rate",
            str(self._config.frame_rate),
            "--seed",
            str(request.seed),
            "--steps",
            str(request.steps),
            "--output",
            str(context.output_path),
        ]
        if request.negative_prompt:
            command += ["--negative-prompt", request.negative_prompt]
        return command
