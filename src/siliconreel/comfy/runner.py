"""Run one MiniMax-H3 prompt on a ComfyUI server and save the clip.

The ``h3-comfy`` adapter spawns this module as its backend process, exactly as
the macOS adapters spawn vpipe. It submits :func:`siliconreel.comfy.graph.build_graph`
over ComfyUI's HTTP API, relays execution events as ``[PROGRESS]`` lines the
shared parser understands, and downloads the finished video to ``--output``.

Progress lines use the same vocabulary as vpipe on purpose: the adapter can then
reuse :class:`~siliconreel.adapters.base.ProgressState` and the bar stays
monotonic even when ComfyUI restarts a stage.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
import urllib.parse
import urllib.request
import uuid
from contextlib import suppress
from pathlib import Path
from typing import Any

from siliconreel.comfy.graph import build_graph
from siliconreel.comfy.ws import WebSocket

#: ComfyUI node id -> the stage it belongs to, using our shared vocabulary.
NODE_STAGE = {
    "1": "loading",
    "2": "loading",
    "3": "loading",
    "4": "loading",
    "8": "encoding",
    "13": "denoising",
    "14": "decoding",
    "15": "muxing",
    "16": "muxing",
    "19": "loading",
}

#: The sampler node is the only one that reports step-level progress.
SAMPLER_NODE = "13"

DEFAULT_TIMEOUT_S = 3 * 60 * 60
DEFAULT_POLL_S = 30.0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="siliconreel.comfy.runner")
    parser.add_argument("--server", default="http://127.0.0.1:8188")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--state", type=Path, default=None, help="Where to write the prompt id.")
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--width", type=int, required=True)
    parser.add_argument("--height", type=int, required=True)
    parser.add_argument("--frames", type=int, required=True)
    parser.add_argument("--steps", type=int, required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--unet", required=True)
    parser.add_argument("--clip", required=True)
    parser.add_argument("--projection", required=True)
    parser.add_argument("--vae", required=True)
    parser.add_argument("--attention", default="comfy kitchen attention")
    parser.add_argument("--shift-video", type=float, default=12.0)
    parser.add_argument("--shift-audio", type=float, default=3.0)
    parser.add_argument("--lora", default="")
    parser.add_argument("--lora-strength", type=float, default=1.0)
    parser.add_argument("--image", default=None, help="First-frame image for image-to-video.")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S)
    parser.add_argument("--poll", type=float, default=DEFAULT_POLL_S)
    return parser


def _configure_stdio() -> None:
    """Emit UTF-8 regardless of the Windows console code page."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            with suppress(ValueError, OSError):
                reconfigure(encoding="utf-8", errors="replace")


def _http_json(url: str, payload: dict[str, Any] | None = None, *, timeout: float = 30.0) -> Any:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"content-type": "application/json"} if data is not None else {}
    request = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read()
    return json.loads(body) if body else {}


def _download(url: str, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with (
        urllib.request.urlopen(url, timeout=120) as response,
        destination.open("wb") as output,
    ):
        while chunk := response.read(1 << 20):
            output.write(chunk)


def emit(stage: str, percent: int) -> None:
    """Print a progress line in the format the shared parser understands."""
    print(f"[PROGRESS] {percent}% of '{stage}'", flush=True)


def _write_state(path: Path | None, prompt_id: str) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"prompt_id": prompt_id}), encoding="utf-8")


def _cancel(base: str, prompt_id: str) -> None:
    """Best-effort removal of a prompt that SiliconReel has abandoned."""
    for url, payload in (
        (f"{base}/queue", {"delete": [prompt_id]}),
        (f"{base}/interrupt", {}),
    ):
        with suppress(OSError, ValueError):
            _http_json(url, payload, timeout=5)


def _connect(base: str, client_id: str, poll: float) -> WebSocket | None:
    """Attach to ComfyUI's event stream; ``None`` when it is unavailable."""
    ws_url = base.replace("https://", "wss://").replace("http://", "ws://")
    socket_client = WebSocket(f"{ws_url}/ws?clientId={client_id}", timeout=poll)
    try:
        socket_client.connect()
    except (OSError, ValueError, ConnectionError) as error:
        print(f"websocket unavailable ({error}); polling /history", flush=True)
        return None
    return socket_client


def _history(base: str, prompt_id: str) -> dict[str, Any] | None:
    try:
        history = _http_json(f"{base}/history/{prompt_id}", timeout=30)
    except OSError:
        return None
    entry = history.get(prompt_id) if isinstance(history, dict) else None
    return entry if isinstance(entry, dict) else None


def _wait(
    socket_client: WebSocket | None,
    base: str,
    prompt_id: str,
    *,
    poll: float,
    timeout: float,
) -> dict[str, Any]:
    """Block until ComfyUI finishes ``prompt_id`` and return its history entry."""
    started = time.monotonic()
    while True:
        if time.monotonic() - started > timeout:
            raise TimeoutError(f"ComfyUI did not finish within {timeout:.0f}s")

        message = socket_client.recv() if socket_client is not None else None
        if message is None:
            if socket_client is None:
                time.sleep(poll)
            entry = _history(base, prompt_id)
            if entry is not None:
                return entry
            continue

        kind = message.get("type")
        data = message.get("data") or {}
        if data.get("prompt_id") not in (None, prompt_id):
            continue

        if kind == "executing":
            node = data.get("node")
            if node is None:
                entry = _history(base, prompt_id)
                if entry is not None:
                    return entry
                continue
            stage = NODE_STAGE.get(str(node))
            if stage is not None:
                emit(stage, 0)
        elif kind == "progress" and str(data.get("node")) == SAMPLER_NODE:
            maximum = int(data.get("max") or 0)
            if maximum > 0:
                value = int(data.get("value") or 0)
                emit("denoising", min(100, max(0, round(100 * value / maximum))))
        elif kind == "execution_success":
            emit("muxing", 100)
            for _attempt in range(20):
                entry = _history(base, prompt_id)
                if entry is not None:
                    return entry
                time.sleep(0.5)
            raise RuntimeError("ComfyUI reported success but wrote no history entry")
        elif kind == "execution_error":
            detail = data.get("exception_message") or data.get("exception_type") or "unknown error"
            raise RuntimeError(f"ComfyUI execution failed: {detail}")
        elif kind == "execution_interrupted":
            raise RuntimeError("ComfyUI interrupted the prompt")


def _video_of(entry: dict[str, Any]) -> dict[str, Any] | None:
    """Find the saved video in a history entry, preferring the SaveVideo node."""
    outputs = entry.get("outputs")
    if not isinstance(outputs, dict):
        return None
    ordered = [outputs.get("16"), *outputs.values()]
    for node_output in ordered:
        if not isinstance(node_output, dict):
            continue
        for item in node_output.get("images") or []:
            if not isinstance(item, dict):
                continue
            filename = str(item.get("filename") or "")
            if filename.lower().endswith((".mp4", ".webm", ".mov")):
                return item
    return None


def _raise_interrupt(_signum: int, _frame: Any) -> None:
    raise KeyboardInterrupt


def _install_signal_handlers() -> None:
    for name in ("SIGINT", "SIGTERM"):
        number = getattr(signal, name, None)
        if number is None:
            continue
        with suppress(ValueError, OSError):
            signal.signal(number, _raise_interrupt)


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = _parser().parse_args(argv)
    base = args.server.rstrip("/")
    prompt_id: str | None = None
    socket_client: WebSocket | None = None

    graph = build_graph(
        prompt=args.prompt,
        width=args.width,
        height=args.height,
        frames=args.frames,
        steps=args.steps,
        seed=args.seed,
        unet=args.unet,
        clip=args.clip,
        projection=args.projection,
        vae=args.vae,
        attention=args.attention,
        shift_video=args.shift_video,
        shift_audio=args.shift_audio,
        lora=args.lora,
        lora_strength=args.lora_strength,
        first_frame=args.image,
    )

    try:
        client_id = uuid.uuid4().hex
        socket_client = _connect(base, client_id, args.poll)
        result = _http_json(f"{base}/prompt", {"prompt": graph, "client_id": client_id})
        prompt_id = str(result["prompt_id"])
        _write_state(args.state, prompt_id)
        print(f"queued prompt_id={prompt_id}", flush=True)
        _install_signal_handlers()

        emit("loading", 0)
        entry = _wait(
            socket_client,
            base,
            prompt_id,
            poll=args.poll,
            timeout=args.timeout,
        )
        video = _video_of(entry)
        if video is None:
            raise RuntimeError("ComfyUI finished but the history entry has no video")
        query = urllib.parse.urlencode(
            {
                "filename": video.get("filename", ""),
                "subfolder": video.get("subfolder", ""),
                "type": video.get("type", "output"),
            }
        )
        _download(f"{base}/view?{query}", args.output)
        print(f"saved to {args.output}", flush=True)
        return 0
    except KeyboardInterrupt:
        if prompt_id is not None:
            _cancel(base, prompt_id)
        print("interrupted", file=sys.stderr, flush=True)
        return 130
    except TimeoutError as error:
        if prompt_id is not None:
            _cancel(base, prompt_id)
        print(f"error: {error}", file=sys.stderr, flush=True)
        return 1
    except Exception as error:
        print(f"error: {error}", file=sys.stderr, flush=True)
        return 1
    finally:
        if socket_client is not None:
            socket_client.close()
        if args.state is not None:
            with suppress(OSError):
                args.state.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
