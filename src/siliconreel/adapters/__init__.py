"""Backend registry.

The keys here are the values accepted by ``GenerationRequest.model``. Adding a
backend means adding a module that satisfies
:class:`~siliconreel.adapters.base.ModelAdapter` and registering it below.
"""

from __future__ import annotations

from siliconreel.adapters.base import ModelAdapter, RunContext
from siliconreel.adapters.comfyui import ComfyH3Adapter, ComfyH3Config
from siliconreel.adapters.h3 import H3Adapter, H3Config
from siliconreel.adapters.ltx import LTXAdapter, LTXConfig
from siliconreel.adapters.wan import WanAdapter, WanConfig

__all__ = [
    "ComfyH3Adapter",
    "ComfyH3Config",
    "H3Adapter",
    "H3Config",
    "LTXAdapter",
    "LTXConfig",
    "ModelAdapter",
    "RunContext",
    "WanAdapter",
    "WanConfig",
    "build_adapters",
]


def build_adapters(
    *,
    h3: H3Config | None = None,
    ltx: LTXConfig | None = None,
    wan: WanConfig | None = None,
    comfyui: ComfyH3Config | None = None,
) -> dict[str, ModelAdapter]:
    """Construct every adapter, reading ``SILICONREEL_*`` env vars by default."""
    adapters: list[ModelAdapter] = [
        H3Adapter(h3 or H3Config.from_env()),
        LTXAdapter(ltx or LTXConfig.from_env()),
        WanAdapter(wan or WanConfig.from_env()),
        ComfyH3Adapter(comfyui or ComfyH3Config.from_env()),
    ]
    return {adapter.spec().key: adapter for adapter in adapters}
