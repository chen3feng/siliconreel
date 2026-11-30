"""MiniMax-H3 (Sulphur-3) through vpipe.

macOS only: vpipe is an Apple-Silicon runtime. The model is a 33B full
fine-tune quantised to W4A8; it peaks near 49 GB, which is why the worker runs
exactly one job at a time.

Two details that cost us hours and are now encoded here:

* ``i8_gemm`` and Sage attention only accelerate on M5-class hardware. On an
  M4 Pro they are no-ops, so the flag stays off by default.
* ``save-video`` needs an explicit bitrate: the default ``h264_videotoolbox``
  path lands around 2 Mbps, which visibly crushes 832x480 detail.
* ``vpipe`` resolves both a bare pipeline name and its model registry
  (``data.mdb``) against the *current* directory, while the worker runs each
  job in a scratch directory. The adapter therefore passes an absolute
  pipeline path and runs the backend from the pipelines directory, and
  preflight reports a missing pipeline instead of letting vpipe fail with
  ``cannot read file``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from siliconreel.adapters.base import (
    BaseAdapter,
    RunContext,
    env_bool,
    env_int,
    env_path,
    env_str,
    executable_issue,
    path_issue,
)
from siliconreel.host import Platform
from siliconreel.models import GenerationRequest, Issue, Mode, ModelSpec, make_issue

DEFAULT_VPIPE = Path("/Applications/Vpipe Manager.app/Contents/Helpers/vpipe")
DEFAULT_DIT = Path("~/Models/minimax-h3/s3_w4a8_fixed.safetensors")
DEFAULT_ENCODER = Path("~/Models/minimax-h3/qwen3vl_32b_minimax_h3_bf16.safetensors")
DEFAULT_PIPELINES = Path("~/Models/minimax-h3")

T2V_PIPELINE = "minimax-h3-text-to-video.vpipeline"
I2V_PIPELINE = "minimax-h3-first-frame-to-video.vpipeline"

DEFAULT_KEY = "local/MiniMax-H3-FL2VA-bf16enc"
DEFAULT_CODEC = "h264_videotoolbox"
DEFAULT_BITRATE = 12_000_000
DEFAULT_I8_GEMM = False


@dataclass(slots=True, frozen=True)
class H3Config:
    """Where vpipe and the H3 weights live.

    All fields can be overridden through ``SILICONREEL_*`` environment
    variables; see ``docs/configuration.md``.
    """

    vpipe: Path = DEFAULT_VPIPE
    registry_key: str = DEFAULT_KEY
    dit: Path = DEFAULT_DIT
    encoder: Path = DEFAULT_ENCODER
    pipelines: Path = DEFAULT_PIPELINES
    codec: str = DEFAULT_CODEC
    bitrate: int = DEFAULT_BITRATE
    i8_gemm: bool = DEFAULT_I8_GEMM

    @classmethod
    def from_env(cls) -> H3Config:
        return cls(
            vpipe=env_path("SILICONREEL_VPIPE", DEFAULT_VPIPE),
            registry_key=env_str("SILICONREEL_H3_KEY", DEFAULT_KEY),
            dit=env_path("SILICONREEL_H3_DIT", DEFAULT_DIT),
            encoder=env_path("SILICONREEL_H3_ENCODER", DEFAULT_ENCODER),
            pipelines=env_path("SILICONREEL_H3_PIPELINES", DEFAULT_PIPELINES),
            codec=env_str("SILICONREEL_H3_CODEC", DEFAULT_CODEC),
            bitrate=env_int("SILICONREEL_H3_BITRATE", DEFAULT_BITRATE),
            i8_gemm=env_bool("SILICONREEL_H3_I8_GEMM", DEFAULT_I8_GEMM),
        )


SPEC = ModelSpec(
    key="h3",
    display_name="MiniMax-H3",
    modes=frozenset({Mode.T2V, Mode.I2V}),
    platforms=frozenset({Platform.MACOS}),
    mem_peak_gb=49.0,
    min_free_disk_gb=8.0,
    # vpipe snaps frame counts to 17n+5: 56 is 2.3 s at 24 fps, 124 is 5 s.
    frame_step=17,
    frame_offset=5,
    min_frames=5,
    max_frames=260,
    dim_align=32,
    max_width=1920,
    max_height=1088,
    est_sec_per_frame=18.5,
)


class H3Adapter(BaseAdapter):
    """Build vpipe command lines for text- and image-to-video."""

    def __init__(self, config: H3Config | None = None) -> None:
        super().__init__()
        self._config = config or H3Config.from_env()

    def spec(self) -> ModelSpec:
        return SPEC

    def environment_issues(self) -> list[Issue]:
        issues = [
            executable_issue(str(self._config.vpipe), env_var="SILICONREEL_VPIPE"),
            path_issue(self._config.dit, env_var="SILICONREEL_H3_DIT"),
            path_issue(self._config.encoder, env_var="SILICONREEL_H3_ENCODER"),
            self._pipeline_issue(T2V_PIPELINE),
            self._pipeline_issue(I2V_PIPELINE),
        ]
        return [item for item in issues if item is not None]

    def _pipeline_issue(self, filename: str) -> Issue | None:
        path = self._config.pipelines.expanduser() / filename
        if path.is_file():
            return None
        return make_issue(
            "missing_pipeline",
            "issue.missing_pipeline",
            path=str(path),
            env="SILICONREEL_H3_PIPELINES",
        )

    def working_directory(self) -> Path | None:
        """vpipe reads its model registry from ``data.mdb`` in the cwd.

        ``register.sh`` creates that registry beside the pipelines, so the
        backend must run there; otherwise ``model-select`` cannot resolve the
        registry key and the tokenizer load fails.
        """
        return self._config.pipelines.expanduser()

    def build_command(self, request: GenerationRequest, context: RunContext) -> list[str]:
        filename = T2V_PIPELINE if request.mode is Mode.T2V else I2V_PIPELINE
        pipeline = self._config.pipelines.expanduser() / filename
        command = [
            str(self._config.vpipe.expanduser()),
            "--launch",
            str(pipeline),
            "--stage-cfg",
            f"text-prompt::text={request.prompt}",
            "--stage-cfg",
            f"model-select::hf_dir={self._config.registry_key}",
        ]
        if request.mode is Mode.I2V:
            if not request.image:
                raise ValueError("image-to-video requires a first-frame image")
            image = Path(request.image).expanduser()
            command += ["--stage-cfg", f"load-image::url={image}"]

        command += [
            "--stage-cfg",
            f"diffusion-conditioner::encoder_dir={self._config.encoder.expanduser()}",
            "--stage-cfg",
            f"generate-video::dit_dir={self._config.dit.expanduser()}",
            "--stage-cfg",
            f"generate-video::width={request.width}",
            "--stage-cfg",
            f"generate-video::height={request.height}",
            "--stage-cfg",
            f"generate-video::frames={request.frames}",
            "--stage-cfg",
            f"generate-video::steps={request.steps}",
            "--stage-cfg",
            f"generate-video::seed={request.seed}",
            "--stage-cfg",
            f"generate-video::i8_gemm={'true' if self._config.i8_gemm else 'false'}",
            "--stage-cfg",
            f"save-video::video_codec={self._config.codec}",
            "--stage-cfg",
            f"save-video::video_bitrate={self._config.bitrate}",
            "--stage-cfg",
            f"save-video::output_url={context.output_path}",
        ]
        return command
