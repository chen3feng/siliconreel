# Configuration

**English** | [简体中文](configuration.zh-CN.md)

SiliconReel reads configuration from environment variables only. There is no
config file to keep in sync, which makes a packaged app, a checkout and a
systemd/launchd unit behave identically.

`siliconreel serve --data-dir PATH` overrides `SILICONREEL_DATA_DIR` for one
run; `--host`, `--port` and `--lang` do the same for their variables.

## Data directories

| Variable | Default (macOS) | Default (Windows) | Purpose |
|---|---|---|---|
| `SILICONREEL_DATA_DIR` | `~/Library/Application Support/SiliconReel` | `%LOCALAPPDATA%\SiliconReel` | Root for everything below |
| `SILICONREEL_OUTPUT_DIR` | `<data>/outputs` | `<data>\outputs` | Finished clips |
| `SILICONREEL_WORK_DIR` | `<data>/work` | `<data>\work` | Job logs and scratch files |
| `SILICONREEL_DB` | `<data>/jobs.sqlite3` | `<data>\jobs.sqlite3` | Queue database |

On Linux the data directory is `$XDG_DATA_HOME/siliconreel`, falling back to
`~/.local/share/siliconreel`.

## Server

| Variable | Default | Notes |
|---|---|---|
| `SILICONREEL_HOST` | `127.0.0.1` | Keep it on loopback; the API has no authentication |
| `SILICONREEL_PORT` | `8765` | |
| `SILICONREEL_LANG` | OS locale | `en` or `zh-CN`; unknown values fall back to `en` |

## MiniMax-H3

| Variable | Default | Notes |
|---|---|---|
| `SILICONREEL_VPIPE` | `/Applications/Vpipe Manager.app/Contents/Helpers/vpipe` | The helper binary, not the GUI launcher |
| `SILICONREEL_H3_KEY` | `local/MiniMax-H3-FL2VA-bf16enc` | Registry key registered with vpipe |
| `SILICONREEL_H3_DIT` | `~/Models/minimax-h3/s3_w4a8_fixed.safetensors` | Quantised 33B DiT |
| `SILICONREEL_H3_ENCODER` | `~/Models/minimax-h3/qwen3vl_32b_minimax_h3_bf16.safetensors` | Text encoder (bf16) |
| `SILICONREEL_H3_PIPELINES` | `~/Models/minimax-h3` | Directory holding the `.vpipeline` files and the vpipe model registry (`data.mdb`). vpipe resolves both against the cwd, so the backend runs there and the adapter passes an absolute pipeline path |
| `SILICONREEL_H3_CODEC` | `h264_videotoolbox` | |
| `SILICONREEL_H3_BITRATE` | `12000000` | Bits per second; the codec default is too low for 832×480 |
| `SILICONREEL_H3_I8_GEMM` | `false` | Only helps on M5-class hardware; no-op on M4 |

## LTX-2.5

| Variable | Default | Notes |
|---|---|---|
| `SILICONREEL_LTX` | `ltx-2-mlx` | Command name or absolute path |
| `SILICONREEL_LTX_MODEL` | `~/Models/ltx-2.5-mlx-q4` | Local weights directory |
| `SILICONREEL_LTX_FPS` | `24` | Frame rate passed to the CLI |

LTX two-stage snaps dimensions to multiples of 64. Request 832×448, not 832×480.

## MiniMax-H3 via ComfyUI (Windows)

The `h3-comfy` backend submits the 8 GB ComfyUI graph to a running server; it
does not load the weights itself. Model names are matched against what the
server reports, so the server may live on another machine.

| Variable | Default | Notes |
|---|---|---|
| `SILICONREEL_COMFYUI_URL` | `http://127.0.0.1:8188` | ComfyUI's HTTP API |
| `SILICONREEL_COMFYUI_UNET` | `minimax_h3_fl2va_pruned_w4a8_mixed.safetensors` | Diffusion model |
| `SILICONREEL_COMFYUI_CLIP` | `qwen3vl_4b_int8_convrot.safetensors` | Text encoder |
| `SILICONREEL_COMFYUI_PROJECTION` | `mmh3-4b-ClipProj-v3-mlp.safetensors` | ClipProj projection |
| `SILICONREEL_COMFYUI_VAE` | `minimax_h3_video_vae_int8_convrot.safetensors` | Video VAE |
| `SILICONREEL_COMFYUI_LORA` | `MiniMax-H3-FL2VA-Acc-8Step_pruned_comfy.safetensors` | Set to an empty string to disable |
| `SILICONREEL_COMFYUI_LORA_STRENGTH` | `1.0` | |
| `SILICONREEL_COMFYUI_ATTENTION` | `comfy kitchen attention` | INT8 attention backend |
| `SILICONREEL_COMFYUI_SHIFT_VIDEO` | `12.0` | Sigma shift |
| `SILICONREEL_COMFYUI_SHIFT_AUDIO` | `3.0` | |

The LoRA is trained for 8 steps; pair it with `--steps 8` (the web UI presets
it). Preflight asks `/object_info` for each file and blocks the job when the
server is down or a weight is not installed.

## Wan 2.2

| Variable | Default | Notes |
|---|---|---|
| `SILICONREEL_WAN_PYTHON` | `python3` | Must be an interpreter with `mlx_video` installed |
| `SILICONREEL_WAN_MODEL` | `~/Models/Wan2.2-TI2V-5B-MLX-Q8` | Converted MLX weights |
| `SILICONREEL_WAN_GUIDE` | `5.0` | TI2V-5B expects 5.0 |
| `SILICONREEL_WAN_SHIFT` | `5.0` | |

## Upscaling

| Variable | Default | Notes |
|---|---|---|
| `SILICONREEL_ESRGAN` | `realesrgan-ncnn-vulkan` | Command name or absolute path |
| `SILICONREEL_ESRGAN_MODEL` | `realesrgan-x4plus` | |
| `SILICONREEL_ESRGAN_SCALE` | `4` | Do not lower it: `-s 2` produces a mosaic on this build |
| `SILICONREEL_ESRGAN_TILE` | `0` | 0 lets the tool pick |
| `SILICONREEL_ESRGAN_BITRATE` | `20000000` | Used by the macOS encoder |
| `SILICONREEL_FFMPEG` | `ffmpeg` | Also used for `ffprobe` discovery |

## Example

```bash
export SILICONREEL_DATA_DIR="$HOME/Videos/siliconreel"
export SILICONREEL_VPIPE="/Applications/Vpipe Manager.app/Contents/Helpers/vpipe"
export SILICONREEL_H3_DIT="$HOME/Models/minimax-h3/s3_w4a8_fixed.safetensors"
export SILICONREEL_H3_ENCODER="$HOME/Models/minimax-h3/qwen3vl_32b_minimax_h3_bf16.safetensors"
export SILICONREEL_H3_PIPELINES="$HOME/Models/minimax-h3"
export SILICONREEL_LTX_MODEL="$HOME/Models/ltx-2.5-mlx-q4"
export SILICONREEL_LANG=zh-CN

siliconreel serve
```

## Checking a configuration

`siliconreel system` prints the resolved platform, memory, free disk and power
state. `GET /api/v1/models` additionally reports, per backend, whether its
binary and weights were found — the same checks preflight runs before a job.
