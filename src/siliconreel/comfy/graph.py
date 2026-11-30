"""The MiniMax-H3 FL2V graph, in ComfyUI's API prompt format.

Node ids match the published community workflow so the two can be diffed by
hand. The values are the ones measured for ``docs/h3-windows-comfy.md``:
W4A8 DiT, Qwen3-VL-4B plus a ClipProj projection, Spectrum forecasting, and an
optional acceleration LoRA on top.
"""

from __future__ import annotations

from typing import Any

#: Spectrum forecasting settings used for the published timings. It skips about
#: 45% of the transformer evaluations and keeps its history in system RAM.
SPECTRUM: dict[str, Any] = {
    "enabled": True,
    "blend_weight": 0.5,
    "degree": 1,
    "ridge_lambda": 0.1,
    "window_size": 2.0,
    "flex_window": 0.75,
    "warmup_steps": 1,
    "tail_actual_steps": 1,
    "max_history": 8,
    "debug": False,
    "history_storage": "system_ram",
    "bootstrap_first_forecast": True,
    "anchor_residual_feedback": False,
    "selective_rollback_correction": False,
    "offline_smoothing_replay": False,
    "audio_blend_weight": 0.0,
    "offline_archive_storage": "system_ram",
    "model_aware_mode": "off",
    "model_aware_risk_threshold": 0.65,
    "model_aware_trust_shrinkage": False,
    "model_aware_replay_generic_correction": False,
    "generic_correction_mode": "coordinate_rls",
    "generic_correction_limiter": "hard_clip",
    "generic_correction_limit": 0.4,
    "generic_correction_attenuation": "no_attenuation",
    "sa_pece_forecast_policy": "balanced",
}


def build_graph(
    *,
    prompt: str,
    width: int,
    height: int,
    frames: int,
    steps: int,
    seed: int,
    unet: str,
    clip: str,
    projection: str,
    vae: str,
    attention: str,
    shift_video: float,
    shift_audio: float,
    lora: str = "",
    lora_strength: float = 1.0,
    first_frame: str | None = None,
    last_frame: str | None = None,
    spectrum: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the API-format prompt ComfyUI accepts at ``POST /prompt``."""
    settings = dict(SPECTRUM)
    if spectrum:
        settings.update(spectrum)

    graph: dict[str, Any] = {
        "1": {
            "class_type": "UNETLoader",
            "inputs": {"unet_name": unet, "weight_dtype": "default"},
        },
        "2": {
            "class_type": "CLIPLoader",
            "inputs": {"clip_name": clip, "type": "krea2", "device": "default"},
        },
        "3": {
            "class_type": "ClipProjApply",
            "inputs": {"clip": ["2", 0], "projection": projection},
        },
        "4": {
            "class_type": "VAELoader",
            "inputs": {"vae_name": vae},
        },
        "5": {
            "class_type": "ModelAttentionBackend",
            "inputs": {
                "model": ["19", 0] if lora else ["1", 0],
                "attention": attention,
            },
        },
        "6": {
            "class_type": "MiniMaxH3SigmaShift",
            "inputs": {"model": ["5", 0], "shift_video": shift_video, "shift_audio": shift_audio},
        },
        "7": {
            "class_type": "SpectrumApplyMiniMaxH3",
            "inputs": {"model": ["6", 0], **settings},
        },
        "8": {
            "class_type": "MiniMaxH3ImageToVideo",
            "inputs": {
                "clip": ["3", 0],
                "vae": ["4", 0],
                "prompt": prompt,
                "width": width,
                "height": height,
                "length": frames,
            },
        },
        "9": {
            "class_type": "BasicGuider",
            "inputs": {"model": ["7", 0], "conditioning": ["8", 0]},
        },
        "10": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "11": {
            "class_type": "BasicScheduler",
            "inputs": {"model": ["7", 0], "scheduler": "simple", "steps": steps, "denoise": 1.0},
        },
        "12": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "13": {
            "class_type": "SamplerCustomAdvanced",
            "inputs": {
                "noise": ["12", 0],
                "guider": ["9", 0],
                "sampler": ["10", 0],
                "sigmas": ["11", 0],
                "latent_image": ["8", 1],
            },
        },
        "14": {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["13", 0], "vae": ["4", 0]},
        },
        "15": {
            "class_type": "CreateVideo",
            "inputs": {"images": ["14", 0], "fps": 24.0},
        },
        "16": {
            "class_type": "SaveVideo",
            "inputs": {
                "video": ["15", 0],
                "filename_prefix": "siliconreel",
                "format": "auto",
                "codec": "auto",
            },
        },
    }

    if lora:
        graph["19"] = {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {"model": ["1", 0], "lora_name": lora, "strength_model": lora_strength},
        }
    if first_frame:
        graph["8"]["inputs"]["first_frame"] = ["17", 0]
        graph["17"] = {"class_type": "LoadImage", "inputs": {"image": first_frame}}
    if last_frame:
        graph["8"]["inputs"]["last_frame"] = ["18", 0]
        graph["18"] = {"class_type": "LoadImage", "inputs": {"image": last_frame}}
    return graph
