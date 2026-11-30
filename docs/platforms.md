# Platform support

**English** | [简体中文](platforms.zh-CN.md)

SiliconReel is built for Apple Silicon today and designed so Windows can be
added without touching the queue, store, API or post-processing layers.

## Support matrix

| Layer | macOS (Apple Silicon) | Windows x64 | Linux |
|---|---|---|---|
| Queue, SQLite, API | Supported | Supported (CI-tested) | Supported (CI-tested) |
| Web UI | Supported | Supported | Supported |
| ffmpeg verification and upscaling | Supported | Supported, libx264 fallback | Supported, libx264 fallback |
| Sleep prevention | `caffeinate` | `SetThreadExecutionState` | No-op |
| H3 / LTX / Wan adapters | Supported | **Not yet** | Not yet |
| Default data directory | `~/Library/Application Support` | `%LOCALAPPDATA%` | `$XDG_DATA_HOME` |

CI runs the test suite on `ubuntu-latest`, `macos-latest` and `windows-latest`,
so the portable layers cannot regress on Windows by accident. The generation
backends are not exercised in CI; they are tested by asserting the argv they
build.

## What is already portable

- **Domain and orchestration** — no POSIX-only calls; paths are `pathlib`.
- **SQLite** — one connection, WAL mode, standard library only.
- **Process spawning** — `asyncio.create_subprocess_exec` with
  `CREATE_NO_WINDOW` on Windows so a GUI launch does not flash consoles.
- **Executable lookup** — `shutil.which`, which honours `PATHEXT` on Windows.
- **Sleep prevention** — `PowerKeeper` uses `caffeinate` on macOS and
  `SetThreadExecutionState` on Windows. Closing a laptop lid still sleeps;
  no user-space process can override that on either OS.
- **Encoding** — `h264_videotoolbox` on macOS, `libx264` elsewhere.
- **Web UI** — static files plus a vendored Alpine.js, no build step; the page
  only speaks HTTP, so it is the same on every OS.

## Why the backends are macOS-only

- **H3** runs through vpipe, a Metal-only runtime.
- **LTX-2.5** runs through MLX, Apple's array framework.
- **Wan 2.2** runs through `mlx_video`.

None of these has a Windows build. A Windows adapter therefore has to call a
different runtime for the same model — for example a CUDA or DirectML pipeline,
or a ComfyUI graph — rather than porting the existing command lines.

That is exactly what the adapter boundary is for: `ModelAdapter` exposes
`spec`, `environment_issues`, `build_command`, `parse_progress` and
`verify_output`. Everything above it is runtime-agnostic.

A first experiment along those lines — MiniMax-H3 on an 8 GB NVIDIA card
through ComfyUI — is recorded in
[h3-windows-comfy.md](h3-windows-comfy.md). It confirms generation works and
raises a quality question the vpipe path should answer.

## Adding a Windows backend

1. Implement `ModelAdapter` in `src/siliconreel/adapters/<name>.py` with
   `platforms=frozenset({Platform.WINDOWS})`.
2. Resolve the runner with `resolve_executable` so `.exe` is found.
3. Build an argv list; never pass a shell string. The worker spawns with
   `create_subprocess_exec` and `CREATE_NO_WINDOW`.
4. Report missing weights and runners from `environment_issues` so preflight
   can block the job before it starts.
5. Parse the runner's progress output into `Progress(fraction, stage_key)`.
6. Register the adapter in `adapters/__init__.py` and add its message keys to
   both locale catalogs.

The existing tests for `h3.py`, `ltx.py` and `wan.py` show the expected shape:
construct the adapter with a config pointing at temporary paths, call
`build_command`, and assert the argv.

## Known portability gaps

- **Memory preflight measures system RAM, not VRAM.** On a unified-memory Mac
  those are the same pool; on a Windows machine with a discrete GPU they are
  not. A Windows adapter should override the memory check or expose a
  GPU-aware probe.
- **Progress formats differ per runtime.** The shared parser handles stage
  banners and tqdm-style percentages; a ComfyUI-based adapter will likely need
  its own `parse_progress`.
- **No GPU-contention detection.** Preflight checks free memory and disk, not
  whether another process is already using the GPU.
- **Path length.** Windows builds without long-path support may reject deep
  output directories; keep `SILICONREEL_DATA_DIR` short.

## Reporting platform issues

Please include the output of `siliconreel system` and the job log
(`GET /api/v1/jobs/{id}/log`) in any platform bug report.
