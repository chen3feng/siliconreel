"""Wan 2.2 TI2V-5B through ``mlx_video``.

Kept for completeness and for fast structural drafts: in our side-by-side test
the 5B model collapsed faces and ignored the scene entirely, so it is not a
good default for photoreal people. The adapter still earns its place because it
is the cheapest way to check plumbing and prompt wording before spending 17
minutes on H3.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from siliconreel.adapters.base import (
    BaseAdapter,
    RunContext,
    env_path,
    env_str,
    executable_issue,
    path_issue,
)
from siliconreel.host import Platform
from siliconreel.models import GenerationRequest, Issue, Mode, ModelSpec

DEFAULT_MODEL_DIR = Path("~/Models/Wan2.2-TI2V-5B-MLX-Q8")
DEFAULT_PYTHON = "python3"
DEFAULT_GUIDE = 5.0
DEFAULT_SHIFT = 5.0
MODULE = "mlx_video.models.wan_2.generate"


@dataclass(slots=True, frozen=True)
class WanConfig:
    """Interpreter with ``mlx_video`` installed, plus the converted weights."""

    python: str = DEFAULT_PYTHON
    model_dir: Path = DEFAULT_MODEL_DIR
    guide_scale: float = DEFAULT_GUIDE
    shift: float = DEFAULT_SHIFT

    @classmethod
    def from_env(cls) -> WanConfig:
        return cls(
            python=env_str("SILICONREEL_WAN_PYTHON", DEFAULT_PYTHON),
            model_dir=env_path("SILICONREEL_WAN_MODEL", DEFAULT_MODEL_DIR),
            guide_scale=float(env_str("SILICONREEL_WAN_GUIDE", str(DEFAULT_GUIDE))),
            shift=float(env_str("SILICONREEL_WAN_SHIFT", str(DEFAULT_SHIFT))),
        )


SPEC = ModelSpec(
    key="wan",
    display_name="Wan 2.2 TI2V-5B",
    modes=frozenset({Mode.T2V}),
    platforms=frozenset({Platform.MACOS}),
    mem_peak_gb=20.0,
    min_free_disk_gb=6.0,
    # 4n+1 frames at 24 fps: 49 is 2 s.
    frame_step=4,
    frame_offset=1,
    min_frames=5,
    max_frames=121,
    dim_align=16,
    max_width=1280,
    max_height=720,
    est_sec_per_frame=18.5,
)


class WanAdapter(BaseAdapter):
    """Build ``python -m mlx_video.models.wan_2.generate`` command lines."""

    def __init__(self, config: WanConfig | None = None) -> None:
        super().__init__()
        self._config = config or WanConfig.from_env()

    def spec(self) -> ModelSpec:
        return SPEC

    def environment_issues(self) -> list[Issue]:
        issues = [
            executable_issue(self._config.python, env_var="SILICONREEL_WAN_PYTHON"),
            path_issue(self._config.model_dir, env_var="SILICONREEL_WAN_MODEL"),
        ]
        return [item for item in issues if item is not None]

    def build_command(self, request: GenerationRequest, context: RunContext) -> list[str]:
        return [
            self._config.python,
            "-m",
            MODULE,
            "--model-dir",
            str(self._config.model_dir.expanduser()),
            "--prompt",
            request.prompt,
            "--width",
            str(request.width),
            "--height",
            str(request.height),
            "--num-frames",
            str(request.frames),
            "--steps",
            str(request.steps),
            "--guide-scale",
            str(self._config.guide_scale),
            "--shift",
            str(self._config.shift),
            "--seed",
            str(request.seed),
            "--output-path",
            str(context.output_path),
        ]
