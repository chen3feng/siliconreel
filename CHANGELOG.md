# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `SILICONREEL_H3_PIPELINES` points at the directory holding the `.vpipeline`
  files and the vpipe model registry (`data.mdb`). Preflight reports a missing
  pipeline as a blocking issue instead of letting vpipe fail mid-job.
- `tools/h3-comfy/` drives the community MiniMax-H3 ComfyUI graph headlessly,
  and `docs/h3-windows-comfy.md` (with a Chinese mirror) records the Windows
  8 GB experiment: model set, timings, and the candidate reasons its frames
  looked better than the vpipe path for the same prompt.
- The bilingual-docs test now covers `docs/h3-windows-comfy.md`.
- `tools/h3-comfy/run_h3.py` is type-checked with the rest of the tree,
  rejects frame counts off the `17n+5` grid and dimensions that are not
  multiples of 32 before submitting, and reports ComfyUI HTTP and connection
  errors as one line instead of a traceback. `tests/test_h3_comfy.py` covers
  the graph and the validation.
- `h3-comfy`: MiniMax-H3 on Windows through ComfyUI. The adapter spawns
  `siliconreel.comfy.runner`, which submits the 8 GB graph over ComfyUI's HTTP
  API, relays WebSocket progress in the same stage vocabulary as vpipe,
  downloads the clip, and removes an abandoned prompt from the server's queue
  on cancel. Preflight probes `/object_info` for the server and every model
  file; `SILICONREEL_COMFYUI_*` configures names and graph values.

### Fixed

- Progress carried over between jobs. Adapters are long-lived and the parser
  never lets the bar move backwards, so every job after the first started at
  the previous job's final fraction. The worker now resets the parser when it
  claims a job.

- H3 jobs failed immediately with `vpipe: cannot read file`, then with a
  tokenizer lookup under the registry key. vpipe resolves both the pipeline
  name and its model registry against the current directory, and the worker
  ran every job in the scratch directory. The adapter now passes an absolute
  pipeline path and runs vpipe from the pipelines directory.
- The progress bar jumped to 93% while H3 was still loading models: any line
  containing `decod` (such as `AudioVaeDecodeStage`) counted as the decoding
  stage. The parser now uses vpipe's `[PROGRESS] N% of '<stage>'` lines and
  only accepts stage banners that start with the stage name; decoding fills
  93-97% and muxing 97-99% instead of pinning the bar.

## [0.2.0] - 2026-11-29

### Added

- Web UI served at `/`: model cards with live availability, a composer with
  debounced preflight, job progress with stage labels, log viewer, inline
  video preview, cancel/retry, English/Chinese switching and light/dark
  themes. Plain HTML, CSS and a vendored Alpine.js — no build step, no CDN.
- `/static` serves the UI from the package, so a wheel install includes it.
- `ui.*` message keys in both catalogs; `tests/test_web.py` fails on a key the
  UI uses but the catalog lacks, and on a key nobody uses.

### Changed

- `GET /` now serves the UI; the REST documentation stays at `/docs`.

## [0.1.0] - 2026-11-29

### Added

- Serial job queue backed by SQLite, with crash recovery that marks
  interrupted jobs on startup.
- Adapters for MiniMax-H3 (vpipe), LTX-2.5 (`ltx-2-mlx`) and Wan 2.2
  (`mlx_video`), each declaring its frame grid, dimension alignment, memory
  peak and supported platforms.
- Preflight that blocks impossible jobs before any GPU time: frame grid,
  resolution alignment, disk, memory, battery, missing binaries and weights.
- Output verification with `ffprobe -count_frames`; a truncated file fails the
  job instead of being published.
- Optional 2x upscaling through Real-ESRGAN 4x plus Lanczos, preserving audio.
- FastAPI surface for jobs, assets, logs, models, preflight and system status.
- Bilingual UI messages (`en`, `zh-CN`) with OS-locale detection and per-request
  negotiation via `?lang=` or `Accept-Language`.
- CLI: `serve`, `submit`, `drain`, `system`.
- CI on Linux, macOS and Windows: ruff, mypy, pytest with coverage.
- Bilingual documentation (English entry point, Chinese mirror).

[0.1.0]: https://github.com/chen3feng/siliconreel/releases/tag/v0.1.0
[0.2.0]: https://github.com/chen3feng/siliconreel/releases/tag/v0.2.0
