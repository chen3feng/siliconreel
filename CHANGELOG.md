# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
