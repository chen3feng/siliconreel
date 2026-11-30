# ruff: noqa: S310 - the server is a user-supplied localhost URL
"""Submit the MiniMax-H3 FL2V low-VRAM graph to a local ComfyUI over HTTP.

This mirrors the community 8GB workflow
(reventadirecta/MiniMax-H3-ComfyUI-8GB-VRAM) but in ComfyUI's API prompt
format, so it can run headless. It is the exact graph behind the Windows run
recorded in docs/h3-windows-comfy.md; see tools/h3-comfy/README.md for setup.

Usage:
    python run_h3.py --prompt "..." --first first_frame.png --last last_frame.png
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from typing import Any


class ComfyError(RuntimeError):
    """A request to ComfyUI failed in a way the user can act on."""


def build_prompt(args: argparse.Namespace) -> dict[str, Any]:
    # Node ids are kept identical to the published workflow for easy diffing.
    graph: dict[str, Any] = {
        "1": {
            "class_type": "UNETLoader",
            "inputs": {
                "unet_name": "minimax_h3_fl2va_pruned_w4a8_mixed.safetensors",
                "weight_dtype": "default",
            },
        },
        "2": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": "qwen3vl_4b_int8_convrot.safetensors",
                "type": "krea2",
                "device": "default",
            },
        },
        "3": {
            "class_type": "ClipProjApply",
            "inputs": {
                "clip": ["2", 0],
                "projection": "mmh3-4b-ClipProj-v3-mlp.safetensors",
            },
        },
        "4": {
            "class_type": "VAELoader",
            "inputs": {"vae_name": "minimax_h3_video_vae_int8_convrot.safetensors"},
        },
        "5": {
            "class_type": "ModelAttentionBackend",
            "inputs": {
                "model": ["19", 0] if args.lora else ["1", 0],
                "attention": "comfy kitchen attention",
            },
        },
        "6": {
            "class_type": "MiniMaxH3SigmaShift",
            "inputs": {"model": ["5", 0], "shift_video": 12.0, "shift_audio": 3.0},
        },
        "7": {
            "class_type": "SpectrumApplyMiniMaxH3",
            "inputs": {
                "model": ["6", 0],
                "enabled": True,
                "blend_weight": 0.5,
                "degree": 1,
                "ridge_lambda": 0.1,
                "window_size": 2.0,
                "flex_window": 0.75,
                "warmup_steps": 1,
                "tail_actual_steps": 1,
                "max_history": 8,
                "debug": args.spectrum_debug,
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
            },
        },
        "8": {
            "class_type": "MiniMaxH3ImageToVideo",
            "inputs": {
                "clip": ["3", 0],
                "vae": ["4", 0],
                "prompt": args.prompt,
                "width": args.width,
                "height": args.height,
                "length": args.length,
                **({} if args.t2v else {"first_frame": ["17", 0], "last_frame": ["18", 0]}),
            },
        },
        "9": {
            "class_type": "BasicGuider",
            "inputs": {"model": ["7", 0], "conditioning": ["8", 0]},
        },
        "10": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "11": {
            "class_type": "BasicScheduler",
            "inputs": {
                "model": ["7", 0],
                "scheduler": "simple",
                "steps": args.steps,
                "denoise": 1.0,
            },
        },
        "12": {"class_type": "RandomNoise", "inputs": {"noise_seed": args.seed}},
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
                "filename_prefix": args.prefix,
                "format": "auto",
                "codec": "auto",
            },
        },
        "17": {
            "class_type": "LoadImage",
            "inputs": {"image": args.first},
        },
        "18": {
            "class_type": "LoadImage",
            "inputs": {"image": args.last},
        },
    }
    if args.lora:
        graph["19"] = {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {
                "model": ["1", 0],
                "lora_name": args.lora,
                "strength_model": args.lora_strength,
            },
        }
    if args.t2v:
        graph.pop("17", None)
        graph.pop("18", None)
    return graph


def validate_size(length: int, width: int, height: int) -> str | None:
    """Return an error message when a size breaks MiniMax-H3's grid."""
    if length % 17 != 5:
        return f"--length must be on the 17n+5 grid (5, 22, ..., 124, 158); got {length}"
    if width % 32 or height % 32:
        return f"--width and --height must be multiples of 32; got {width}x{height}"
    return None


def post_json(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"content-type": "application/json"})
    return _read_json(req, url)


def get_json(url: str) -> dict[str, Any]:
    return _read_json(url, url)


def _read_json(target: str | urllib.request.Request, url: str) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(target, timeout=60) as resp:
            body: dict[str, Any] = json.loads(resp.read())
            return body
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")
        raise ComfyError(f"HTTP {error.code} from {url}: {detail}") from error
    except urllib.error.URLError as error:
        raise ComfyError(f"cannot reach ComfyUI at {url}: {error.reason}") from error


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", default="http://127.0.0.1:8188")
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--t2v", action="store_true", help="Text-to-video; ignore keyframes.")
    parser.add_argument("--first", default="first_frame.png")
    parser.add_argument("--last", default="last_frame.png")
    parser.add_argument("--width", type=int, default=608)
    parser.add_argument("--height", type=int, default=352)
    parser.add_argument("--length", type=int, default=124)
    parser.add_argument("--steps", type=int, default=20)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--prefix", default="siliconreel_h3_test")
    parser.add_argument("--lora", default=None, help="LoRA filename in models/loras.")
    parser.add_argument("--lora-strength", type=float, default=1.0)
    parser.add_argument("--timeout", type=int, default=7200)
    parser.add_argument("--spectrum-debug", action="store_true")
    args = parser.parse_args()
    problem = validate_size(args.length, args.width, args.height)
    if problem:
        parser.error(problem)

    prompt = build_prompt(args)
    client_id = uuid.uuid4().hex
    try:
        result = post_json(f"{args.server}/prompt", {"prompt": prompt, "client_id": client_id})
        prompt_id = result["prompt_id"]
        print(f"queued prompt_id={prompt_id}", flush=True)
        return _wait_for(args, prompt_id)
    except ComfyError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


def _wait_for(args: argparse.Namespace, prompt_id: str) -> int:
    started = time.time()
    last_note = 0.0
    while True:
        history = get_json(f"{args.server}/history/{prompt_id}")
        entry = history.get(prompt_id)
        if entry:
            status = entry.get("status", {})
            print(json.dumps(status, indent=2, ensure_ascii=False), flush=True)
            outputs = entry.get("outputs", {})
            print("outputs:", json.dumps(outputs, ensure_ascii=False), flush=True)
            return 0 if status.get("status_str") == "success" else 1
        elapsed = time.time() - started
        if elapsed > args.timeout:
            print(f"timed out after {elapsed:.0f}s", file=sys.stderr)
            return 2
        if elapsed - last_note >= 15:
            last_note = elapsed
            queue = get_json(f"{args.server}/queue")
            running = len(queue.get("queue_running", []))
            pending = len(queue.get("queue_pending", []))
            print(f"[{elapsed:6.0f}s] running={running} pending={pending}", flush=True)
        time.sleep(2)


if __name__ == "__main__":
    raise SystemExit(main())
