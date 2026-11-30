# SiliconReel

**English** | [简体中文](README.zh-CN.md)

[![CI](https://github.com/chen3feng/siliconreel/actions/workflows/ci.yml/badge.svg)](https://github.com/chen3feng/siliconreel/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)

A local video-generation studio for Apple Silicon. SiliconReel puts
MiniMax-H3, LTX-2.5 and Wan 2.2 behind one queue, one API and one output
library, so you can compare them on the same prompt without juggling shell
scripts.

![The SiliconReel web UI](docs/screenshot.png)

> **Status:** the backend, job queue, HTTP API and web UI are implemented and
> tested. Model weights are **not** bundled.

## Why another wrapper

These three backends fail in different, complementary ways, and choosing one is
a per-shot decision rather than a per-project one:

| | MiniMax-H3 (Sulphur-3) | LTX-2.5 | Wan 2.2 TI2V-5B |
|---|---|---|---|
| Size | 33B, W4A8 | 22B distilled | 5B |
| 56 frames @ 832×480 | ~17 min | ~2 min | ~15 min |
| Strength | structure, prompt adherence, hands | speed, natural skin | fast drafts |
| Weakness | slow, waxy skin at 480p | soft faces, weak scene understanding | not competitive for people |

SiliconReel keeps each backend as an isolated adapter, serialises jobs because
H3 peaks near 49 GB, and verifies every output by counting real frames — a full
disk once produced a silently truncated clip with exit code 0. The measured
figures and the quirks each adapter encodes are in
[docs/backends.md](docs/backends.md).

On Windows, H3 runs through ComfyUI as the `h3-comfy` backend instead of vpipe;
LTX and Wan stay macOS-only. See
[docs/h3-windows-comfy.md](docs/h3-windows-comfy.md).

## Requirements

- macOS on Apple Silicon (M-series), or Windows x64 for the H3 ComfyUI
  backend; see [docs/platforms.md](docs/platforms.md).
- Python 3.11 or newer.
- The backend you want to use:
  - **H3** — vpipe with the Sulphur-3 weights registered.
  - **H3 on Windows** — a running ComfyUI with the 8 GB H3 graph.
  - **LTX** — the `ltx-2-mlx` CLI and the `ltx-2.5-mlx-q4` weights.
  - **Wan** — a Python environment with `mlx_video` and the converted weights.
- `ffmpeg` and `ffprobe` on `PATH`. Real-ESRGAN is only needed for 2× upscaling.

## Install

```bash
git clone https://github.com/chen3feng/siliconreel.git
cd siliconreel
uv venv
uv pip install -e ".[dev]"
```

Without `uv`, `python -m venv .venv && pip install -e ".[dev]"` works too.

## Quick start

Point SiliconReel at your weights (defaults are documented in
[docs/configuration.md](docs/configuration.md)):

```bash
export SILICONREEL_VPIPE="/Applications/Vpipe Manager.app/Contents/Helpers/vpipe"
export SILICONREEL_H3_DIT="$HOME/Models/minimax-h3/s3_w4a8_fixed.safetensors"
export SILICONREEL_H3_ENCODER="$HOME/Models/minimax-h3/qwen3vl_32b_minimax_h3_bf16.safetensors"
export SILICONREEL_H3_PIPELINES="$HOME/Models/minimax-h3"   # holds the .vpipeline files
export SILICONREEL_LTX_MODEL="$HOME/Models/ltx-2.5-mlx-q4"
```

Check the machine, then start the server:

```bash
siliconreel system
siliconreel serve            # UI at http://127.0.0.1:8765/
```

Queue a job from the CLI:

```bash
siliconreel submit --model h3 --prompt "a woman turns toward a candle-lit window" \
  --frames 56 --steps 16 --upscale 2
```

Or over HTTP:

```bash
curl -s http://127.0.0.1:8765/api/v1/jobs \
  -H 'content-type: application/json' \
  -d '{"model":"ltx","prompt":"a fox in fresh snow","width":832,"height":448,"frames":57,"steps":8}'
```

The API is documented live at `/docs`. Every response carries both machine
message keys and a rendered `message` in the negotiated language (`?lang=`,
`Accept-Language`, or the OS locale).

## Web UI

`siliconreel serve` also opens a single-page studio at
<http://127.0.0.1:8765/>. It is plain HTML, CSS and a vendored Alpine.js: no
build step, no CDN, no network access, so it works offline and from a wheel
install.

- Model cards show live availability; a backend whose binaries or weights are
  missing is disabled with the same explanation preflight would give.
- The form checks the environment as you type and blocks submission on errors.
  The UI does not reimplement frame or resolution rules — it asks the server.
- Jobs refresh every two seconds with progress, stage, log and an inline video
  preview; cancel and retry are one click.
- The interface follows the OS language, switches between English and
  Simplified Chinese, and remembers the choice.
- Light and dark themes follow the system setting, and the layout reflows down
  to phone width.

## How it works

```text
CLI / HTTP ──► FastAPI ──► SQLite queue ──► serial worker ──► adapter ──► backend
                    ▲                            │
                    └────── progress, assets ◄───┴── ffprobe verification ──► Real-ESRGAN
```

- **Adapters** declare their frame grid, dimension alignment, memory peak and
  supported platforms, so preflight rejects impossible jobs before GPU time.
- **The worker** runs one job at a time, streams the backend log, keeps the
  machine awake, and marks anything left mid-flight as `interrupted` on restart.
- **Verification** counts real frames with `ffprobe`; a mismatch fails the job
  instead of publishing a truncated clip.

Details: [docs/architecture.md](docs/architecture.md).

## Documentation

| Document | Contents |
|---|---|
| [docs/backends.md](docs/backends.md) | Measured timings, per-backend quirks, choosing a backend |
| [docs/architecture.md](docs/architecture.md) | Layers, data model, job lifecycle, failure handling |
| [docs/configuration.md](docs/configuration.md) | Every environment variable and default |
| [docs/platforms.md](docs/platforms.md) | macOS today, the Windows plan, what is portable |
| [docs/h3-windows-comfy.md](docs/h3-windows-comfy.md) | H3 on Windows through ComfyUI: setup, timings, open quality question |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Development setup, checks, commit style |

## Development

```bash
ruff check . && ruff format --check .
mypy
pytest --cov
```

CI runs the same three commands on Linux, which also proves the orchestration
layer does not depend on macOS. Backend adapters are tested by asserting the
argv they build, not by running model weights.

## License

MIT — see [LICENSE](LICENSE). Model weights and third-party binaries keep their
own licenses; SiliconReel never downloads or redistributes them.
