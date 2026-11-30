"""The ComfyUI backend: argv, preflight probes, graph wiring and runner I/O.

Nothing here talks to a real ComfyUI server; the HTTP and WebSocket edges are
replaced with fakes, the same way the macOS adapters are tested by argv.
"""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from siliconreel.adapters.base import RunContext
from siliconreel.adapters.comfyui import ComfyH3Adapter, ComfyH3Config
from siliconreel.comfy import runner
from siliconreel.comfy.graph import build_graph
from siliconreel.comfy.ws import WebSocket, encode_client_frame, read_server_frame
from siliconreel.host import Platform
from siliconreel.models import GenerationRequest, Mode

NODES = {
    "UNETLoader": "unet_name",
    "CLIPLoader": "clip_name",
    "ClipProjApply": "projection",
    "VAELoader": "vae_name",
    "LoraLoaderModelOnly": "lora_name",
}


# ------------------------------------------------------------------ fixtures


def _ctx(tmp_path: Path) -> RunContext:
    return RunContext(output_path=tmp_path / "job1.mp4", work_dir=tmp_path / "work")


def _config(**overrides: Any) -> ComfyH3Config:
    values: dict[str, Any] = {"server": "http://127.0.0.1:8188"}
    values.update(overrides)
    return ComfyH3Config(**values)


def _request(**overrides: Any) -> GenerationRequest:
    values: dict[str, Any] = {
        "model": "h3-comfy",
        "mode": Mode.T2V,
        "prompt": "a fox",
        "width": 480,
        "height": 864,
        "frames": 158,
        "steps": 8,
        "seed": 42,
    }
    values.update(overrides)
    return GenerationRequest(**values)


def _arg(command: list[str], flag: str) -> str:
    return command[command.index(flag) + 1]


def _graph(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "prompt": "a fox",
        "width": 480,
        "height": 864,
        "frames": 158,
        "steps": 8,
        "seed": 42,
        "unet": "u.safetensors",
        "clip": "c.safetensors",
        "projection": "p.safetensors",
        "vae": "v.safetensors",
        "attention": "comfy kitchen attention",
        "shift_video": 12.0,
        "shift_audio": 3.0,
    }
    values.update(overrides)
    return build_graph(**values)


class _FakeSocket:
    """Stands in for :class:`siliconreel.comfy.ws.WebSocket`."""

    def __init__(self, messages: list[dict[str, Any]]) -> None:
        self.messages = list(messages)
        self.closed = False

    def recv(self) -> dict[str, Any] | None:
        return self.messages.pop(0) if self.messages else None

    def close(self) -> None:
        self.closed = True


# ------------------------------------------------------------------- adapter


def test_spec_matches_the_windows_experiment() -> None:
    spec = ComfyH3Adapter(_config()).spec()
    assert spec.key == "h3-comfy"
    assert spec.platforms == frozenset({Platform.WINDOWS})
    assert spec.frame_rule == "17n+5"
    assert spec.dim_align == 32
    assert spec.frames_valid(158)
    assert spec.dimensions_valid(480, 864)


def test_command_runs_the_runner_with_the_measured_graph(tmp_path: Path) -> None:
    adapter = ComfyH3Adapter(_config())
    context = _ctx(tmp_path)
    command = adapter.build_command(_request(), context)

    assert command[:3] == [sys.executable, "-m", "siliconreel.comfy.runner"]
    assert _arg(command, "--server") == "http://127.0.0.1:8188"
    assert _arg(command, "--output") == str(context.output_path)
    assert _arg(command, "--state") == str(context.work_dir / "job1.comfy.json")
    assert _arg(command, "--prompt") == "a fox"
    assert _arg(command, "--width") == "480"
    assert _arg(command, "--height") == "864"
    assert _arg(command, "--frames") == "158"
    assert _arg(command, "--steps") == "8"
    assert _arg(command, "--seed") == "42"
    assert _arg(command, "--shift-video") == "12"
    assert _arg(command, "--shift-audio") == "3"
    assert _arg(command, "--lora") == "MiniMax-H3-FL2VA-Acc-8Step_pruned_comfy.safetensors"
    assert "--image" not in command


def test_command_without_lora_omits_the_lora_flags(tmp_path: Path) -> None:
    adapter = ComfyH3Adapter(_config(lora=""))
    command = adapter.build_command(_request(), _ctx(tmp_path))
    assert "--lora" not in command


def test_i2v_passes_the_first_frame(tmp_path: Path) -> None:
    image = tmp_path / "first.png"
    adapter = ComfyH3Adapter(_config())
    command = adapter.build_command(_request(mode=Mode.I2V, image=str(image)), _ctx(tmp_path))
    assert _arg(command, "--image") == str(image)


def test_i2v_without_image_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="first-frame"):
        ComfyH3Adapter(_config()).build_command(_request(mode=Mode.I2V), _ctx(tmp_path))


def test_progress_lines_from_the_runner_are_understood() -> None:
    adapter = ComfyH3Adapter(_config())
    step = adapter.parse_progress("[PROGRESS] 50% of 'denoising'")
    assert step is not None
    assert step.stage_key == "stage.denoising"
    assert 0.49 < step.fraction < 0.51

    saved = adapter.parse_progress("saved to out.mp4")
    assert saved is not None
    assert saved.stage_key == "stage.muxing"


# ----------------------------------------------------------------- preflight


def _fake_object_info(files: dict[str, list[str]]) -> Any:
    def info(server: str, node: str, *, timeout: float = 2.0) -> dict[str, Any]:
        assert server == "http://127.0.0.1:8188"
        return {"input": {"required": {NODES[node]: [files[node], {}]}}}

    return info


def test_environment_reports_an_unreachable_server(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(server: str, node: str, *, timeout: float = 2.0) -> dict[str, Any]:
        raise OSError("connection refused")

    monkeypatch.setattr("siliconreel.adapters.comfyui._object_info", refuse)
    issues = ComfyH3Adapter(_config()).environment_issues()
    assert [item.code for item in issues] == ["comfyui_unreachable"]
    assert issues[0].params["url"] == "http://127.0.0.1:8188"


def test_environment_reports_a_missing_custom_node(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(server: str, node: str, *, timeout: float = 2.0) -> dict[str, Any]:
        raise LookupError(node)

    monkeypatch.setattr("siliconreel.adapters.comfyui._object_info", missing)
    issues = ComfyH3Adapter(_config()).environment_issues()
    assert [item.code for item in issues] == ["comfyui_missing_node"]


def test_environment_reports_missing_model_files(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config()
    files = {
        "UNETLoader": [config.unet],
        "CLIPLoader": [config.clip],
        "ClipProjApply": [config.projection],
        "VAELoader": [config.vae],
        "LoraLoaderModelOnly": [],  # the LoRA is not installed
    }
    monkeypatch.setattr("siliconreel.adapters.comfyui._object_info", _fake_object_info(files))
    issues = ComfyH3Adapter(config).environment_issues()
    assert [item.code for item in issues] == ["missing_comfy_model"]
    assert issues[0].params["file"] == config.lora


def test_environment_is_clean_when_every_file_is_offered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config()
    files = {
        "UNETLoader": [config.unet],
        "CLIPLoader": [config.clip],
        "ClipProjApply": [config.projection],
        "VAELoader": [config.vae],
        "LoraLoaderModelOnly": [config.lora],
    }
    monkeypatch.setattr("siliconreel.adapters.comfyui._object_info", _fake_object_info(files))
    assert ComfyH3Adapter(config).environment_issues() == []


# ---------------------------------------------------------------- cancelling


def test_cancel_hook_deletes_the_prompt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    context = _ctx(tmp_path)
    context.work_dir.mkdir(parents=True)
    state = context.work_dir / "job1.comfy.json"
    state.write_text(json.dumps({"prompt_id": "abc"}), encoding="utf-8")
    calls: list[tuple[str, dict[str, Any]]] = []

    def record(url: str, payload: dict[str, Any], *, timeout: float = 5.0) -> None:
        calls.append((url, payload))

    monkeypatch.setattr("siliconreel.adapters.comfyui._post", record)
    ComfyH3Adapter(_config()).cancel_hook(context)

    assert calls[0] == ("http://127.0.0.1:8188/queue", {"delete": ["abc"]})
    assert calls[1][0] == "http://127.0.0.1:8188/interrupt"
    assert not state.exists()


def test_cancel_hook_without_state_does_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        "siliconreel.adapters.comfyui._post",
        lambda url, payload, **kwargs: calls.append(url),
    )
    ComfyH3Adapter(_config()).cancel_hook(_ctx(tmp_path))
    assert calls == []


# -------------------------------------------------------------------- graph


def test_graph_is_text_to_video_without_lora() -> None:
    graph = _graph()
    assert "19" not in graph
    assert "17" not in graph and "18" not in graph
    assert graph["5"]["inputs"]["model"] == ["1", 0]
    assert graph["8"]["inputs"]["length"] == 158
    assert graph["11"]["inputs"]["steps"] == 8
    assert graph["7"]["inputs"]["history_storage"] == "system_ram"


def test_graph_wires_lora_and_keyframes() -> None:
    graph = _graph(
        lora="l.safetensors",
        lora_strength=0.8,
        first_frame="a.png",
        last_frame="b.png",
    )
    assert graph["19"]["inputs"]["lora_name"] == "l.safetensors"
    assert graph["19"]["inputs"]["strength_model"] == 0.8
    assert graph["5"]["inputs"]["model"] == ["19", 0]
    assert graph["8"]["inputs"]["first_frame"] == ["17", 0]
    assert graph["8"]["inputs"]["last_frame"] == ["18", 0]


def test_graph_accepts_spectrum_overrides() -> None:
    graph = _graph(spectrum={"blend_weight": 0.25})
    assert graph["7"]["inputs"]["blend_weight"] == 0.25
    assert graph["7"]["inputs"]["degree"] == 1


# --------------------------------------------------------------- websocket


def _reader(data: bytes) -> Any:
    position = 0

    def read(count: int) -> bytes:
        nonlocal position
        chunk = data[position : position + count]
        position += count
        if len(chunk) != count:
            raise AssertionError("short read")
        return chunk

    return read


def test_client_frames_are_masked() -> None:
    frame = encode_client_frame(0x1, b"hi", mask_key=b"\x01\x02\x03\x04")
    assert frame == bytes([0x81, 0x82, 1, 2, 3, 4, ord("h") ^ 1, ord("i") ^ 2])


def test_reads_an_unmasked_server_text_frame() -> None:
    assert read_server_frame(_reader(b"\x81\x05hello")) == (True, 0x1, b"hello")


def test_reads_an_extended_length_frame() -> None:
    body = b"x" * 200
    frame = b"\x81\x7e" + struct.pack("!H", len(body)) + body
    assert read_server_frame(_reader(frame))[2] == body


def test_unmasks_a_server_frame_that_should_not_be_masked() -> None:
    key = b"\x01\x02\x03\x04"
    masked = bytes(byte ^ key[index % 4] for index, byte in enumerate(b"hi"))
    frame = bytes([0x81, 0x80 | 2]) + key + masked
    assert read_server_frame(_reader(frame))[2] == b"hi"


def test_reads_a_ping_frame() -> None:
    fin, opcode, payload = read_server_frame(_reader(b"\x89\x00"))
    assert (fin, opcode, payload) == (True, 0x9, b"")


class _SocketStub:
    """Feeds pre-built frames to a :class:`WebSocket` without a network."""

    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = list(chunks)
        self.sent: list[bytes] = []
        self.closed = False

    def recv(self, count: int) -> bytes:
        if not self.chunks:
            raise TimeoutError
        return self.chunks.pop(0)

    def sendall(self, data: bytes) -> None:
        self.sent.append(data)

    def close(self) -> None:
        self.closed = True


def _frame(payload: bytes, *, opcode: int = 0x1, fin: bool = True) -> bytes:
    assert len(payload) < 126
    return bytes([(0x80 if fin else 0) | opcode, len(payload)]) + payload


def _ws(*chunks: bytes) -> tuple[WebSocket, _SocketStub]:
    client = WebSocket("ws://127.0.0.1:8188/ws")
    stub = _SocketStub(list(chunks))
    client._socket = cast(Any, stub)  # no network in unit tests
    return client, stub


def test_ws_recv_decodes_json_text() -> None:
    client, _ = _ws(_frame(b'{"type":"status"}'))
    assert client.recv() == {"type": "status"}


def test_ws_recv_answers_ping_then_returns_the_next_message() -> None:
    client, stub = _ws(_frame(b"", opcode=0x9), _frame(b'{"type":"progress"}'))
    assert client.recv() == {"type": "progress"}
    assert stub.sent[0][0] == 0x8A  # masked pong


def test_ws_recv_joins_fragmented_text() -> None:
    client, _ = _ws(_frame(b'{"a":', fin=False), _frame(b"1}", opcode=0x0))
    assert client.recv() == {"a": 1}


def test_ws_recv_ignores_binary_frames() -> None:
    client, _ = _ws(_frame(b"\x00\x01", opcode=0x2))
    assert client.recv() == {}


def test_ws_recv_raises_on_close() -> None:
    client, _ = _ws(_frame(b"", opcode=0x8))
    with pytest.raises(ConnectionError):
        client.recv()


def test_ws_recv_returns_none_when_idle() -> None:
    client, _ = _ws()
    assert client.recv() is None


def test_ws_close_sends_a_close_frame() -> None:
    client, stub = _ws()
    client.close()
    assert stub.sent and stub.sent[0][0] == 0x88
    assert stub.closed


# ------------------------------------------------------------------- runner


def test_video_of_prefers_the_save_video_node() -> None:
    entry = {
        "outputs": {
            "14": {"images": [{"filename": "preview.png"}]},
            "16": {"images": [{"filename": "clip.mp4", "subfolder": "video", "type": "output"}]},
        }
    }
    video = runner._video_of(entry)
    assert video is not None and video["filename"] == "clip.mp4"


def test_video_of_returns_none_without_a_video() -> None:
    assert runner._video_of({"outputs": {"16": {"images": [{"filename": "x.png"}]}}}) is None


def test_wait_reports_steps_and_returns_history(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    entry = {"outputs": {"16": {"images": [{"filename": "clip.mp4"}]}}}
    monkeypatch.setattr(runner, "_history", lambda base, prompt_id: entry)
    socket_client = cast(
        Any,
        _FakeSocket(
            [
                {"type": "executing", "data": {"prompt_id": "p", "node": "13"}},
                {
                    "type": "progress",
                    "data": {"prompt_id": "p", "node": "13", "value": 4, "max": 8},
                },
                {"type": "execution_success", "data": {"prompt_id": "p"}},
            ]
        ),
    )

    result = runner._wait(socket_client, "http://x", "p", poll=1.0, timeout=10.0)
    assert result is entry
    output = capsys.readouterr().out
    assert "[PROGRESS] 0% of 'denoising'" in output
    assert "[PROGRESS] 50% of 'denoising'" in output
    assert "[PROGRESS] 100% of 'muxing'" in output


def test_wait_ignores_other_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    entry: dict[str, Any] = {"outputs": {}}
    monkeypatch.setattr(runner, "_history", lambda base, prompt_id: entry)
    socket_client = cast(
        Any,
        _FakeSocket(
            [
                {
                    "type": "progress",
                    "data": {"prompt_id": "other", "node": "13", "value": 1, "max": 8},
                },
                {"type": "execution_success", "data": {"prompt_id": "p"}},
            ]
        ),
    )
    assert runner._wait(socket_client, "http://x", "p", poll=1.0, timeout=10.0) is entry


def test_wait_raises_on_execution_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "_history", lambda base, prompt_id: None)
    socket_client = cast(
        Any,
        _FakeSocket(
            [{"type": "execution_error", "data": {"prompt_id": "p", "exception_message": "boom"}}]
        ),
    )
    with pytest.raises(RuntimeError, match="boom"):
        runner._wait(socket_client, "http://x", "p", poll=1.0, timeout=10.0)


def test_wait_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "_history", lambda base, prompt_id: None)
    socket_client = cast(Any, _FakeSocket([]))
    with pytest.raises(TimeoutError):
        runner._wait(socket_client, "http://x", "p", poll=0.001, timeout=0.02)


def test_main_submits_and_downloads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = tmp_path / "out.mp4"
    state = tmp_path / "state.json"
    prompt_id = "prompt-1"
    submitted: dict[str, Any] = {}

    def fake_connect(base: str, client_id: str, poll: float) -> Any:
        return _FakeSocket([{"type": "execution_success", "data": {"prompt_id": prompt_id}}])

    def fake_http(url: str, payload: dict[str, Any] | None = None, *, timeout: float = 30.0) -> Any:
        if url.endswith("/prompt"):
            submitted.update(payload or {})
            return {"prompt_id": prompt_id}
        if url.endswith(f"/history/{prompt_id}"):
            return {
                prompt_id: {
                    "outputs": {
                        "16": {
                            "images": [
                                {"filename": "clip.mp4", "subfolder": "video", "type": "output"}
                            ]
                        }
                    }
                }
            }
        raise AssertionError(f"unexpected URL {url}")

    def fake_download(url: str, destination: Path) -> None:
        assert "filename=clip.mp4" in url
        destination.write_bytes(b"video")

    monkeypatch.setattr(runner, "_connect", fake_connect)
    monkeypatch.setattr(runner, "_http_json", fake_http)
    monkeypatch.setattr(runner, "_download", fake_download)
    monkeypatch.setattr(runner, "_install_signal_handlers", lambda: None)

    code = runner.main(
        [
            "--output",
            str(output),
            "--state",
            str(state),
            "--prompt",
            "a fox",
            "--width",
            "480",
            "--height",
            "864",
            "--frames",
            "158",
            "--steps",
            "8",
            "--seed",
            "42",
            "--unet",
            "u",
            "--clip",
            "c",
            "--projection",
            "p",
            "--vae",
            "v",
        ]
    )

    assert code == 0
    assert output.read_bytes() == b"video"
    assert submitted["prompt"]["8"]["inputs"]["prompt"] == "a fox"
    assert submitted["prompt"]["11"]["inputs"]["steps"] == 8
    assert not state.exists()


def test_main_returns_nonzero_when_submission_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(url: str, payload: dict[str, Any] | None = None, *, timeout: float = 30.0) -> Any:
        raise OSError("connection refused")

    monkeypatch.setattr(runner, "_connect", lambda base, client_id, poll: None)
    monkeypatch.setattr(runner, "_http_json", refuse)
    monkeypatch.setattr(runner, "_install_signal_handlers", lambda: None)

    code = runner.main(
        [
            "--output",
            str(tmp_path / "out.mp4"),
            "--prompt",
            "a fox",
            "--width",
            "480",
            "--height",
            "864",
            "--frames",
            "158",
            "--steps",
            "8",
            "--seed",
            "42",
            "--unet",
            "u",
            "--clip",
            "c",
            "--projection",
            "p",
            "--vae",
            "v",
        ]
    )
    assert code == 1
