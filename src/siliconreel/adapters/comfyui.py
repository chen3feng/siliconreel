"""MiniMax-H3 through ComfyUI on Windows.

ComfyUI runs the community 8 GB graph on an 8 GB NVIDIA card (see
``docs/h3-windows-comfy.md``). The adapter does not spawn ComfyUI itself: it
spawns ``python -m siliconreel.comfy.runner``, which submits the graph over
ComfyUI's HTTP API, relays progress as ``[PROGRESS]`` lines, and downloads the
finished clip. That keeps the worker contract unchanged — a backend is still a
subprocess that writes ``--output``.

Preflight asks the server which model files it offers (``/object_info``), so a
missing weight is reported before any GPU time is spent, and a server that is
not running blocks the job with a message that says so.

The server may be remote; model names are the only thing checked locally.
"""

from __future__ import annotations

import json
import sys
import urllib.request
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from siliconreel.adapters.base import (
    BaseAdapter,
    RunContext,
    env_float,
    env_str,
)
from siliconreel.host import Platform
from siliconreel.models import (
    GenerationRequest,
    Issue,
    Mode,
    ModelSpec,
    make_issue,
)

DEFAULT_SERVER = "http://127.0.0.1:8188"
DEFAULT_UNET = "minimax_h3_fl2va_pruned_w4a8_mixed.safetensors"
DEFAULT_CLIP = "qwen3vl_4b_int8_convrot.safetensors"
DEFAULT_PROJECTION = "mmh3-4b-ClipProj-v3-mlp.safetensors"
DEFAULT_VAE = "minimax_h3_video_vae_int8_convrot.safetensors"
DEFAULT_LORA = "MiniMax-H3-FL2VA-Acc-8Step_pruned_comfy.safetensors"
DEFAULT_ATTENTION = "comfy kitchen attention"
DEFAULT_SHIFT_VIDEO = 12.0
DEFAULT_SHIFT_AUDIO = 3.0
DEFAULT_LORA_STRENGTH = 1.0

PROBE_TIMEOUT_S = 2.0


@dataclass(slots=True, frozen=True)
class ComfyH3Config:
    """Where the ComfyUI server is and which files its graph loads."""

    server: str = DEFAULT_SERVER
    unet: str = DEFAULT_UNET
    clip: str = DEFAULT_CLIP
    projection: str = DEFAULT_PROJECTION
    vae: str = DEFAULT_VAE
    lora: str = DEFAULT_LORA
    lora_strength: float = DEFAULT_LORA_STRENGTH
    attention: str = DEFAULT_ATTENTION
    shift_video: float = DEFAULT_SHIFT_VIDEO
    shift_audio: float = DEFAULT_SHIFT_AUDIO

    @classmethod
    def from_env(cls) -> ComfyH3Config:
        return cls(
            server=env_str("SILICONREEL_COMFYUI_URL", DEFAULT_SERVER),
            unet=env_str("SILICONREEL_COMFYUI_UNET", DEFAULT_UNET),
            clip=env_str("SILICONREEL_COMFYUI_CLIP", DEFAULT_CLIP),
            projection=env_str("SILICONREEL_COMFYUI_PROJECTION", DEFAULT_PROJECTION),
            vae=env_str("SILICONREEL_COMFYUI_VAE", DEFAULT_VAE),
            # Set to an empty string to run without the acceleration LoRA.
            lora=env_str("SILICONREEL_COMFYUI_LORA", DEFAULT_LORA),
            lora_strength=env_float("SILICONREEL_COMFYUI_LORA_STRENGTH", DEFAULT_LORA_STRENGTH),
            attention=env_str("SILICONREEL_COMFYUI_ATTENTION", DEFAULT_ATTENTION),
            shift_video=env_float("SILICONREEL_COMFYUI_SHIFT_VIDEO", DEFAULT_SHIFT_VIDEO),
            shift_audio=env_float("SILICONREEL_COMFYUI_SHIFT_AUDIO", DEFAULT_SHIFT_AUDIO),
        )


SPEC = ModelSpec(
    key="h3-comfy",
    display_name="MiniMax-H3 (ComfyUI)",
    modes=frozenset({Mode.T2V, Mode.I2V}),
    platforms=frozenset({Platform.WINDOWS}),
    # The DiT streams through 8 GB of VRAM; system RAM peaks near 20 GB.
    mem_peak_gb=20.0,
    min_free_disk_gb=8.0,
    # Same model, same grid: 17n+5 frames, 32 px alignment.
    frame_step=17,
    frame_offset=5,
    min_frames=5,
    max_frames=260,
    dim_align=32,
    max_width=1920,
    max_height=1088,
    # 480x864x158 with 8 steps took 6:10, about 2.3 s per frame.
    est_sec_per_frame=2.5,
)

#: Nodes whose file lists preflight checks, and the file each one needs.
_MODEL_CHECKS: tuple[tuple[str, str], ...] = (
    ("UNETLoader", "unet_name"),
    ("CLIPLoader", "clip_name"),
    ("ClipProjApply", "projection"),
    ("VAELoader", "vae_name"),
    ("LoraLoaderModelOnly", "lora_name"),
)


def _object_info(server: str, node: str, *, timeout: float = PROBE_TIMEOUT_S) -> dict[str, Any]:
    """Return one node's schema, or raise ``LookupError`` when it is missing."""
    url = f"{server.rstrip('/')}/object_info/{node}"
    with urllib.request.urlopen(url, timeout=timeout) as response:
        payload = json.loads(response.read())
    if not isinstance(payload, dict) or node not in payload:
        raise LookupError(node)
    schema = payload[node]
    return schema if isinstance(schema, dict) else {}


def _combo_options(schema: dict[str, Any], field: str) -> list[str] | None:
    """The file list behind a combo input, or ``None`` when it is not one."""
    spec = schema.get("input", {}).get("required", {}).get(field)
    if isinstance(spec, list) and spec and isinstance(spec[0], list):
        return [str(item) for item in spec[0]]
    return None


def _post(url: str, payload: dict[str, Any], *, timeout: float = 5.0) -> None:
    """POST a small JSON body and ignore the response."""
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"content-type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout):
        pass


def _state_path(context: RunContext) -> Path:
    """Where the runner records its prompt id for cancellation."""
    return context.work_dir / f"{context.output_path.stem}.comfy.json"


class ComfyH3Adapter(BaseAdapter):
    """Run the H3 ComfyUI graph as a backend process."""

    def __init__(self, config: ComfyH3Config | None = None) -> None:
        super().__init__()
        self._config = config or ComfyH3Config.from_env()

    def spec(self) -> ModelSpec:
        return SPEC

    def environment_issues(self) -> list[Issue]:
        try:
            offered = self._offered_files()
        except LookupError as error:
            return [
                make_issue(
                    "comfyui_missing_node",
                    "issue.comfyui_missing_node",
                    node=str(error),
                    url=self._config.server,
                )
            ]
        except (OSError, ValueError) as error:
            return [
                make_issue(
                    "comfyui_unreachable",
                    "issue.comfyui_unreachable",
                    url=self._config.server,
                    detail=str(error),
                )
            ]

        issues: list[Issue] = []
        for node, _field, filename in self._wanted_files():
            options = offered.get(node)
            if options is None or filename in options:
                continue
            issues.append(
                make_issue(
                    "missing_comfy_model",
                    "issue.missing_comfy_model",
                    file=filename,
                    node=node,
                    server=self._config.server,
                )
            )
        return issues

    def _wanted_files(self) -> list[tuple[str, str, str]]:
        wanted = [
            ("UNETLoader", "unet_name", self._config.unet),
            ("CLIPLoader", "clip_name", self._config.clip),
            ("ClipProjApply", "projection", self._config.projection),
            ("VAELoader", "vae_name", self._config.vae),
        ]
        if self._config.lora:
            wanted.append(("LoraLoaderModelOnly", "lora_name", self._config.lora))
        return wanted

    def _offered_files(self) -> dict[str, list[str] | None]:
        """Ask the server for the file list behind each combo input."""
        fields = dict(_MODEL_CHECKS)
        offered: dict[str, list[str] | None] = {}
        for node, _field, _filename in self._wanted_files():
            schema = _object_info(self._config.server, node)
            offered[node] = _combo_options(schema, fields[node])
        return offered

    def build_command(self, request: GenerationRequest, context: RunContext) -> list[str]:
        command = [
            sys.executable,
            "-m",
            "siliconreel.comfy.runner",
            "--server",
            self._config.server,
            "--output",
            str(context.output_path),
            "--state",
            str(_state_path(context)),
            "--prompt",
            request.prompt,
            "--width",
            str(request.width),
            "--height",
            str(request.height),
            "--frames",
            str(request.frames),
            "--steps",
            str(request.steps),
            "--seed",
            str(request.seed),
            "--unet",
            self._config.unet,
            "--clip",
            self._config.clip,
            "--projection",
            self._config.projection,
            "--vae",
            self._config.vae,
            "--attention",
            self._config.attention,
            "--shift-video",
            f"{self._config.shift_video:g}",
            "--shift-audio",
            f"{self._config.shift_audio:g}",
        ]
        if request.mode is Mode.I2V:
            if not request.image:
                raise ValueError("image-to-video requires a first-frame image")
            command += ["--image", str(Path(request.image).expanduser())]
        if self._config.lora:
            command += [
                "--lora",
                self._config.lora,
                "--lora-strength",
                f"{self._config.lora_strength:g}",
            ]
        return command

    def cancel_hook(self, context: RunContext) -> None:
        """Remove an abandoned prompt from ComfyUI's queue.

        The worker kills the runner with ``TerminateProcess`` on Windows, which
        runs no cleanup in the child, so cancellation is completed here.
        """
        state = _state_path(context)
        try:
            prompt_id = str(json.loads(state.read_text(encoding="utf-8"))["prompt_id"])
        except (OSError, ValueError, KeyError, TypeError):
            return
        for url, payload in (
            (f"{self._config.server.rstrip('/')}/queue", {"delete": [prompt_id]}),
            (f"{self._config.server.rstrip('/')}/interrupt", {}),
        ):
            with suppress(OSError):
                _post(url, payload)
        with suppress(OSError):
            state.unlink(missing_ok=True)
