# MiniMax-H3 on Windows through ComfyUI

**English** | [简体中文](h3-windows-comfy.zh-CN.md)

This page records the experiment behind the `h3-comfy` adapter. SiliconReel's
native H3 adapter needs vpipe, which has no Windows build, so H3 on Windows
runs the community 8 GB ComfyUI graph instead: the adapter submits it over HTTP
to a ComfyUI server and downloads the result.

To see whether H3 could generate at all on a small NVIDIA GPU, we ran that
workflow headless and compared the frames with the vpipe path at a similar
size. It works, and the frames looked better than what the macOS path produced
for the same prompt. This page keeps the exact setup, the measurements, and the
candidate explanations — the quality difference itself is still unexplained.

## Reference machine

- Windows 10 Pro (build 19045), NVIDIA GeForce RTX 3060 Ti, 8 GB VRAM,
  driver 616.56.
- ComfyUI 0.46.0 portable (Windows/NVIDIA build), started with
  `--lowvram --fp16-vae`.
- 24 fps output, one job at a time, no upscaling.

## Model set

| Role | File | Size |
|---|---|---|
| DiT | `minimax_h3_fl2va_pruned_w4a8_mixed.safetensors` | 12.5 GB |
| Text encoder | `qwen3vl_4b_int8_convrot.safetensors` | 5.1 GB |
| Conditioning projection | `mmh3-4b-ClipProj-v3-mlp.safetensors` | 480 MB |
| VAE | `minimax_h3_video_vae_int8_convrot.safetensors` | 3.0 GB |
| Acceleration LoRA | `MiniMax-H3-FL2VA-Acc-8Step_pruned_comfy.safetensors` | 1.73 GB |

Two custom nodes are required: `ComfyUI-ClipProj` (applies the projection) and
`ComfyUI-Spectrum-MiniMax-H3` (feature forecasting). The text encoder is
Qwen3-VL-4B plus a learned projection into the DiT's conditioning space — the
community 8 GB recipe uses this in place of a 32B encoder.

The LoRA is rank 64; ComfyUI reported 308 patches attached.

## Graph

- Attention: `ModelAttentionBackend` with `comfy kitchen attention` (INT8).
- Sigma shift: `shift_video` 12.0, `shift_audio` 3.0.
- Spectrum: enabled, blend 0.5, degree 1, ridge 0.1, window 2.0, flex 0.75,
  warmup 1, tail 1, max history 8, history in system RAM.
- Sampler: `euler`, scheduler `simple`, denoise 1.0.
- Frame grid `17n+5`, dimensions aligned to 32 px (same as the adapter).

At 20 steps Spectrum ran 11 real transformer evaluations and forecast 9, with
no fallbacks, keeping 306.7 MB of history in system RAM.

## Measurements

Text-to-video, seed 42, prompt: *"Cinematic live-action video. A young woman
slowly turns toward a candle-lit window, warm rim light on her hair, fine skin
texture, shallow depth of field, subtle handheld camera push-in, dust motes in
the air, 35mm film look, natural continuous motion."*

| Resolution | Frames | Steps | LoRA | Sampling | Wall clock |
|---|---|---|---|---|---|
| 608×352 | 124 | 20 | – | 1:53 | 6:07 |
| 608×352 | 124 | 12 | – | 0:54 | 2:42 |
| 608×352 | 124 | 8 | 8-step | 0:43 | 3:40 |
| 480×864 | 158 | 20 | – | 11:28 | 16:26 |
| 480×864 | 158 | 8 | 8-step | 1:40 | 6:10 |

Wall clock is ComfyUI's `execution_start` to `execution_success`, including
model load. Sampling time comes from the log. The first 8-step run pays a
one-time LoRA load and model re-initialisation (about 1.5 min), which is why
its wall clock is not proportionally lower.

What the runs showed:

- 12 steps without the LoRA is visibly worse than 20 — softness and artefacts.
- 8 steps with the LoRA is close to 20 steps at both sizes. At 480×864 it is
  2.7× faster (16:26 → 6:10) for a result we could not separate by eye from the
  20-step base.
- At 480×864×158 the stills show individual hair strands, skin texture under
  the rim light and clean candle bokeh. The opening frame lands tighter on the
  candles than the 20-step base, so the LoRA also changes framing slightly.

Quality here means "judged by eye on frames extracted with ffmpeg". No metric
was computed, and the sample is one prompt.

## What differs from the vpipe path

These are hypotheses for the macOS side to test, not conclusions. Ordered from
easiest to hardest to check.

1. **DiT weights.** The ComfyUI build is `fl2va_pruned_w4a8_mixed`. vpipe loads
   its own Sulphur-3 W4A8 build. Pruning recipe, calibration set and revision
   may all differ. Compare file hashes and model cards first.
2. **Text encoder.** PC: Qwen3-VL-4B int8 plus a learned projection. Mac:
   whatever encoder vpipe's pipeline declares. A larger encoder should win, so
   if PC is ahead this is probably not the cause — but a projection trained
   against this specific DiT build could matter, and the encoder is easy to
   confirm from the pipeline file.
3. **Sigma shift.** PC uses `shift_video` 12.0. A higher shift spends more of
   the schedule on structure; if vpipe defaults lower, the same step count
   distributes differently.
4. **Acceleration LoRA.** The 8-step LoRA is trained for FL2VA and changes the
   sampling trajectory. Try the same LoRA (or a vpipe-format equivalent) at a
   matched step count on the Mac.
5. **Attention backend.** `comfy kitchen attention` is INT8 attention. Metal
   attention differs numerically; INT8 attention can add high-frequency detail
   as easily as artefacts.
6. **Sampler and scheduler.** `euler` + `simple`. If vpipe uses a different
   sampler or sigma schedule, that alone changes the look.
7. **VAE.** The int8 `convrot` VAE decode. A different decode changes perceived
   sharpness and contrast even when the latent is identical.
8. **Framing.** 480×864 portrait puts more pixels on the subject than 832×480
   landscape. Some of the "better" impression may be composition. Compare at
   the same aspect ratio before concluding.

Spectrum skips about 45% of the transformer evaluations and the output is still
sharp, so it is unlikely to be the source of extra detail; if anything it
should cost some.

## Comparing fairly

Match prompt, seed, resolution, frame count (on the `17n+5` grid) and fps.
Extract stills with ffmpeg and compare frames rather than playback. Record the
hash of every weight file on both sides — a different revision of any one of
them invalidates the comparison.

## Running it from SiliconReel

Start ComfyUI with the flags above, then point SiliconReel at it and submit an
`h3-comfy` job:

```bash
export SILICONREEL_COMFYUI_URL=http://127.0.0.1:8188
siliconreel serve
siliconreel submit --model h3-comfy --mode t2v --width 480 --height 864 \
  --frames 158 --steps 8 --seed 42 --prompt "..."
```

Preflight asks the server which model files it offers and blocks the job when
the server is down or a weight is missing. Progress comes from ComfyUI's
WebSocket and is relayed in the same stage vocabulary as vpipe. Cancelling the
job removes the prompt from ComfyUI's queue. Every name is configurable; see
[configuration.md](configuration.md).

## Reproducing the raw graph

[tools/h3-comfy/README.md](../tools/h3-comfy/README.md) has the model layout,
the ComfyUI flags and the exact command for driving the same graph without
SiliconReel. `tools/h3-comfy/run_h3.py` submits it in ComfyUI's API format.
