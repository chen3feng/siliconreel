# Backend evaluation

**English** | [简体中文](backends.zh-CN.md)

SiliconReel wraps three local video models because they fail differently.
This page records the observations behind the adapters: what was measured,
what each backend is good at, and which quirks are now enforced in code.

The timings are planning figures from local runs on one machine, not a
controlled benchmark. Model builds, macOS versions, thermal state and prompt
length all move them. Treat them as orders of magnitude.

## Reference machine

- Apple M4 Pro, 48 GB unified memory, macOS.
- One job at a time; a fresh backend process per job; weights on local disk.
- 24 fps output; no upscaling.
- Wall clock from job start to `done`, including model load, excluding
  download and preflight.

## Planning figures

| | MiniMax-H3 (Sulphur-3) | LTX-2.5 | Wan 2.2 TI2V-5B |
|---|---|---|---|
| Parameters / precision | 33B, W4A8 | 22B, distilled | 5B, Q8 |
| Steps in the UI presets | 16 | 8 | 30 |
| 56 frames @ 832×480 | ~17 min | ~2 min | ~15 min |
| Per-frame estimate (`est_sec_per_frame`) | 18.5 s | 2.2 s | 18.5 s |
| Peak memory | ~49 GB | ~20 GB | ~20 GB |
| Frame grid | 17n+5 | 8n+1 | 4n+1 |
| Dimension alignment | 32 px | 64 px | 16 px |

The step counts are the UI presets, not a controlled comparison; the CLI
defaults to 16 steps for every backend. The per-frame estimates are exposed by
the API (`est_sec_per_frame`) for clients that want an ETA. They are
conservative: for Wan the estimate sits above the observed wall clock, so an
ETA does not promise more than the machine delivers.

## What each backend is for

| | Strength | Weakness | Use it for |
|---|---|---|---|
| H3 | structure, prompt adherence, hands | slow; waxy skin at 480p | final shots with people or complex staging |
| LTX | speed, natural skin | soft faces, weak scene understanding | iteration, skin close-ups, drafts |
| Wan | small, quick to set up | not competitive for photoreal people | cheap drafts, motion blocking |

H3 is roughly eight times slower than LTX for the same shot. The queue is
serial because two H3 jobs would not fit in memory at once, not because of the
speed difference.

## Windows: H3 through ComfyUI

`h3-comfy` runs the same model on Windows through ComfyUI — W4A8 DiT,
Qwen3-VL-4B plus a ClipProj projection, Spectrum forecasting, 8-step
acceleration LoRA. On an RTX 3060 Ti (8 GB) it produced frames that looked
better than the vpipe path for the same prompt, at about 2.5 s per frame. The
adapter submits the graph over HTTP to a ComfyUI server and downloads the
result. The setup, timings and the still-open quality question are in
[h3-windows-comfy.md](h3-windows-comfy.md).

## Quirks the adapters encode

### Frame grids

Each backend silently changes a frame count that does not fit its grid; it
does not fail. The adapters therefore validate before spawning:

- H3: `17n+5` (56, 73, 90, ...).
- LTX: `8n+1` (57, 65, ...).
- Wan: `4n+1` (49, 57, ...).

### Dimension alignment

- H3: multiples of 32.
- LTX: multiples of 64. The two-stage pipeline snaps 832×480 to 832×448, so
  SiliconReel rejects the odd size instead of shipping a resolution the user
  did not ask for.
- Wan: multiples of 16.

### Memory

H3 peaks near 49 GB, more than the 48 GB reference machine has, yet runs
because vpipe streams weights from disk. Preflight therefore treats **total**
RAM as the hard ceiling and "available" memory only as a warning: macOS counts
reclaimable cache as used, so an available-memory check would block the very
machine that had just rendered the clip.

### Progress

LTX runs a second denoising pass that restarts at 0%. The progress parser
keeps the reported fraction monotonic and interpolates tqdm percentages
inside the denoising stage.

### Verification

A backend exiting 0 is not proof of a valid file: a full disk once produced
42 of 57 frames with exit code 0. Every output is checked with
`ffprobe -count_frames`, and a mismatch fails the job.

### Upscaling

Real-ESRGAN's ncnn build produces a mosaic at 2x and 3x; only 4x works.
SiliconReel runs 4x, then Lanczos-downscales to 2x and preserves the original
audio.

### H3 i8 GEMM

`SILICONREEL_H3_I8_GEMM` only helps M5-class hardware and is a no-op on M4;
it is off by default.

## Reproducing

Configuration and the exact environment variables are in
[configuration.md](configuration.md); the preflight rules and verification
flow are in [architecture.md](architecture.md). To time a backend, submit one
job with `siliconreel submit` and read the wall clock from the job log.
