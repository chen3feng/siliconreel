# Architecture

**English** | [简体中文](architecture.zh-CN.md)

SiliconReel is a local, single-user service. It has no account system, no
network exposure beyond the loopback interface, and no cloud dependency. The
design goal is to make long, expensive, failure-prone renders boring: queue
them, watch them, and never publish a truncated file.

## Layers

```text
┌──────────────────────────────────────────────────────────────┐
│  CLI (__main__.py)              HTTP API (api.py, FastAPI)   │
├──────────────────────────────────────────────────────────────┤
│  Worker (worker.py)  — one job at a time, owns the lifecycle │
├──────────────────────────────────────────────────────────────┤
│  Preflight (preflight.py)       Store (db.py, SQLite)        │
├──────────────────────────────────────────────────────────────┤
│  Adapters (adapters/)  — h3 | ltx | wan, argv only           │
├──────────────────────────────────────────────────────────────┤
│  Host (host.py) · Media (media.py) · Upscale (postprocess.py)│
└──────────────────────────────────────────────────────────────┘
```

Each layer only imports downward. `models.py` and `i18n.py` are leaves that
everyone may use. The adapters know nothing about the queue; the queue knows
nothing about vpipe. Backend measurements and the quirks each adapter encodes
are in [backends.md](backends.md).

## Module map

| Module | Responsibility |
|---|---|
| `models.py` | `Job`, `GenerationRequest`, `ModelSpec`, `Issue`, `Asset`, statuses |
| `host.py` | Platform detection, disk/memory probes, sleep prevention |
| `i18n.py` | Locale negotiation and message catalogs (`en`, `zh-CN`) |
| `settings.py` | Data directories, bind address, environment overrides |
| `db.py` | SQLite schema, queue claims, crash recovery, asset index |
| `preflight.py` | Request and environment validation |
| `adapters/` | One backend per module; builds argv, parses progress |
| `media.py` | `ffprobe` wrapper that counts real frames |
| `postprocess.py` | Real-ESRGAN 4x + Lanczos 2x pipeline |
| `worker.py` | Serial execution, logging, cancellation, verification |
| `api.py` | REST endpoints, locale-aware payloads, serves the UI |
| `web/` | No-build UI: HTML, CSS and a vendored Alpine.js |
| `__main__.py` | `serve`, `submit`, `drain`, `system` |

The UI is static files under `web/`, served by `api.py` at `/` and `/static`.
It holds no business rules: model availability comes from
`/api/v1/models`, validation from `/api/v1/preflight`, and labels from the
locale catalog fetched at startup. The browser and the worker therefore cannot
disagree about what is runnable.

## Data model

### Job status

```text
queued ──► preflight ──► running ──► postprocess ──► done
              │              │             │
              ├──► blocked   ├──► failed   └──► failed
              └──► interrupted (on restart)
```

`blocked` means preflight refused the job before any GPU time was spent; it is
retryable once the environment is fixed. `interrupted` is written on startup
for jobs that were mid-flight when the process died, because the backend
subprocess cannot survive its parent in a useful state.

### Tables

`jobs` stores the request as JSON plus denormalised columns used for listing
(`model`, `status`, `created_at`) and progress (`progress`, `stage_key`).
`assets` stores measured metadata for every output file: width, height, real
frame count, duration, byte size. Assets reference jobs with `ON DELETE
CASCADE`, so the media library can be cleaned by deleting a job.

Schema changes bump `PRAGMA user_version`. A database newer than the running
build is refused rather than silently misread.

## Preflight

Preflight returns *all* findings at once, each as a localisable `Issue`:

- **Model rules** — frame grid (`17n+5`, `8n+1`, `4n+1`), dimension alignment,
  maximum resolution, step and seed bounds.
- **Platform** — the adapter's supported platforms must include this host.
- **Resources** — free disk below the adapter's requirement is an error.
  Total memory below 60% of the adapter's peak is an error; available memory
  below the peak is a warning, because macOS counts reclaimable cache as used
  and H3 streams weights (a 48 GB machine runs a 49 GB peak job). Battery
  power is always a warning.
- **Inputs** — image-to-video needs a readable first frame.
- **Adapter environment** — missing binaries or weights.

Errors block the job; warnings are logged and surfaced but do not stop it.

## Worker

The worker claims the oldest `queued` row atomically, runs preflight, then
spawns the adapter's command with `asyncio.create_subprocess_exec`. It reads
stdout line by line, appends to `<work_dir>/<job_id>.log`, and updates progress
at most every two seconds to avoid write amplification.

Progress parsing is deliberately tolerant: stage banners set a baseline, tqdm
percentages interpolate denoising, and the reported fraction never moves
backwards (LTX emits a second denoising pass starting at 0%).

On success the worker verifies the file with `ffprobe -count_frames`, optionally
upscales, re-verifies, indexes an asset, and only then marks the job `done`.

Cancellation terminates the subprocess and records `error.cancelled`. Shutdown
terminates any child before the process exits, so a 49 GB H3 run is never
orphaned.

## Verification

A backend exiting 0 is not proof of a valid file. We have seen a full disk
produce 42 of 57 frames with exit code 0. Every output is therefore checked
for existence, non-zero size, readable video stream, and exact frame count.
A mismatch fails the job.

## Upscaling

Upscaling is post-processing, not a backend feature. The pipeline extracts
frames with ffmpeg, runs Real-ESRGAN at 4x (the only working scale on the ncnn
build), and re-encodes at 2x with Lanczos downscaling, preserving the original
audio track. On macOS it uses `h264_videotoolbox`; elsewhere it falls back to
libx264.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/health` | Liveness and version |
| GET | `/api/v1/system` | Host, queue counts, active job |
| GET | `/api/v1/models` | Capabilities and availability |
| GET | `/api/v1/locales` | Shipped locales |
| GET | `/api/v1/locales/{locale}` | Message catalog for the UI |
| POST | `/api/v1/preflight` | Validate without enqueueing |
| POST | `/api/v1/jobs` | Enqueue |
| GET | `/api/v1/jobs` | List, filter by status |
| GET | `/api/v1/jobs/{id}` | Detail with assets |
| POST | `/api/v1/jobs/{id}/cancel` | Terminate or dequeue |
| POST | `/api/v1/jobs/{id}/retry` | Requeue a terminal job |
| GET | `/api/v1/jobs/{id}/assets` | Output files |
| GET | `/api/v1/jobs/{id}/log` | Backend log tail |
| GET | `/api/v1/files/{asset_id}` | Download an asset |

Payloads carry message keys *and* rendered messages in the negotiated locale,
so a client can either use the catalog for full i18n or display `message`
directly.

## Extending

A new backend implements `ModelAdapter` (`spec`, `environment_issues`,
`build_command`, `parse_progress`, `verify_output`) and is registered in
`adapters/__init__.py`. Nothing else changes: preflight, queueing, verification,
the API and the UI pick it up from the spec.

A Windows backend follows the same route. See
[platforms.md](platforms.md) for what is already portable and what a Windows
adapter still needs.
