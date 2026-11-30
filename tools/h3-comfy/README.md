# Headless MiniMax-H3 on ComfyUI (Windows)

`run_h3.py` submits the community 8 GB MiniMax-H3 graph to a running ComfyUI
through its HTTP API, so the pipeline can be driven from a script or wrapped by
a SiliconReel adapter. The measurements and the open quality question are in
[docs/h3-windows-comfy.md](../../docs/h3-windows-comfy.md).

This is an experiment, not a supported backend.

## Requirements

- ComfyUI 0.46.0 or newer, which ships `MiniMaxH3ImageToVideo` and
  `MiniMaxH3SigmaShift`.
- Custom nodes `ComfyUI-ClipProj` and `ComfyUI-Spectrum-MiniMax-H3`.
- Model files placed under the ComfyUI tree:

```
ComfyUI/models/diffusion_models/minimax_h3_fl2va_pruned_w4a8_mixed.safetensors
ComfyUI/models/text_encoders/qwen3vl_4b_int8_convrot.safetensors
ComfyUI/models/clip_projections/mmh3-4b-ClipProj-v3-mlp.safetensors
ComfyUI/models/vae/minimax_h3_video_vae_int8_convrot.safetensors
ComfyUI/models/loras/MiniMax-H3-FL2VA-Acc-8Step_pruned_comfy.safetensors
```

The model names come from the community 8 GB workflow
(`reventadirecta/MiniMax-H3-ComfyUI-8GB-VRAM`); download them from the sources
that workflow lists and keep the filenames, because the graph refers to them by
name.

## Start ComfyUI

```bash
./python_embeded/python.exe -s ComfyUI/main.py \
  --windows-standalone-build --lowvram --fp16-vae --port 8188
```

`--lowvram` streams the W4A8 DiT through an 8 GB card; `--fp16-vae` keeps VAE
decoding out of the low-VRAM path.

## Run

Text-to-video, 480×864, 158 frames, 8 steps with the acceleration LoRA — the
configuration in the docs table:

```bash
python run_h3.py \
  --prompt "Cinematic live-action video. A young woman slowly turns toward a candle-lit window, warm rim light on her hair, fine skin texture, shallow depth of field, subtle handheld camera push-in, dust motes in the air, 35mm film look, natural continuous motion." \
  --t2v --width 480 --height 864 --length 158 --steps 8 \
  --lora MiniMax-H3-FL2VA-Acc-8Step_pruned_comfy.safetensors \
  --prefix sr_h3_lora8_hq
```

Image-to-video: drop `--t2v` and pass `--first first_frame.png --last
last_frame.png` (files go in `ComfyUI/input/`).

Useful flags:

| Flag | Default | Notes |
|---|---|---|
| `--steps` | 20 | 8 with the LoRA, 20 without |
| `--length` | 124 | must be `17n+5` |
| `--width` / `--height` | 608 / 352 | multiples of 32 |
| `--lora` | off | filename under `models/loras` |
| `--lora-strength` | 1.0 | |
| `--spectrum-debug` | off | prints forecast decisions |
| `--server` | `http://127.0.0.1:8188` | |

The script polls `/history` and prints the status and output paths when the job
finishes. Outputs land in `ComfyUI/output/` (the graph uses `SaveVideo` with
the `--prefix` you pass). It rejects a frame count off the `17n+5` grid or
dimensions that are not multiples of 32 before submitting, and prints a single
line for a refused connection or an HTTP error.
