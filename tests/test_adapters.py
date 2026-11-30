"""Adapters are tested by their argv, never by loading weights."""

from __future__ import annotations

from pathlib import Path

import pytest

from siliconreel.adapters.base import (
    RunContext,
    env_bool,
    env_int,
    env_str,
    executable_issue,
    path_issue,
    verify_video,
)
from siliconreel.adapters.h3 import H3Adapter, H3Config
from siliconreel.adapters.ltx import LTXAdapter, LTXConfig
from siliconreel.adapters.wan import WanAdapter, WanConfig
from siliconreel.media import MediaError, MediaInfo
from siliconreel.models import GenerationRequest, Mode


def _ctx(tmp_path: Path) -> RunContext:
    return RunContext(output_path=tmp_path / "out.mp4", work_dir=tmp_path)


def _stage(command: list[str], key: str) -> str | None:
    try:
        index = command.index("--stage-cfg")
    except ValueError:
        return None
    for item in command[index:]:
        if item.startswith(f"{key}="):
            return item.split("=", 1)[1]
    return None


def _h3(tmp_path: Path) -> H3Adapter:
    return H3Adapter(
        H3Config(
            vpipe=tmp_path / "vpipe",
            dit=tmp_path / "dit.safetensors",
            encoder=tmp_path / "enc.safetensors",
            pipelines=tmp_path,
        )
    )


def test_h3_t2v_command(tmp_path: Path) -> None:
    request = GenerationRequest(
        model="h3", mode=Mode.T2V, prompt="a fox", frames=56, steps=16, seed=6
    )
    command = _h3(tmp_path).build_command(request, _ctx(tmp_path))

    assert command[0] == str(tmp_path / "vpipe")
    assert command[2] == str(tmp_path / "minimax-h3-text-to-video.vpipeline")
    assert _stage(command, "text-prompt::text") == "a fox"
    assert _stage(command, "generate-video::frames") == "56"
    assert _stage(command, "generate-video::steps") == "16"
    assert _stage(command, "generate-video::seed") == "6"
    assert _stage(command, "generate-video::i8_gemm") == "false"
    assert _stage(command, "save-video::output_url") == str(tmp_path / "out.mp4")
    assert _stage(command, "generate-video::dit_dir") == str(tmp_path / "dit.safetensors")


def test_h3_runs_from_the_pipelines_directory(tmp_path: Path) -> None:
    # vpipe finds its model registry (data.mdb) in the cwd.
    assert _h3(tmp_path).working_directory() == tmp_path


def test_h3_i2v_adds_the_keyframe(tmp_path: Path) -> None:
    image = tmp_path / "first.png"
    request = GenerationRequest(model="h3", mode=Mode.I2V, prompt="turn", image=str(image))
    command = _h3(tmp_path).build_command(request, _ctx(tmp_path))
    assert command[2] == str(tmp_path / "minimax-h3-first-frame-to-video.vpipeline")
    assert _stage(command, "load-image::url") == str(image)


def test_h3_i2v_without_image_raises(tmp_path: Path) -> None:
    request = GenerationRequest(model="h3", mode=Mode.I2V, prompt="turn")
    try:
        _h3(tmp_path).build_command(request, _ctx(tmp_path))
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("build_command accepted i2v without an image")


def test_h3_reports_missing_files(tmp_path: Path) -> None:
    codes = {item.code for item in _h3(tmp_path).environment_issues()}
    assert codes == {"missing_binary", "missing_model", "missing_pipeline"}

    (tmp_path / "vpipe").write_text("#!/bin/sh\n")
    (tmp_path / "dit.safetensors").write_bytes(b"x")
    (tmp_path / "enc.safetensors").write_bytes(b"x")
    (tmp_path / "minimax-h3-text-to-video.vpipeline").write_text("{}")
    (tmp_path / "minimax-h3-first-frame-to-video.vpipeline").write_text("{}")
    assert _h3(tmp_path).environment_issues() == []


def test_ltx_command(tmp_path: Path) -> None:
    adapter = LTXAdapter(LTXConfig(executable=str(tmp_path / "ltx"), model=tmp_path / "weights"))
    request = GenerationRequest(
        model="ltx",
        mode=Mode.T2V,
        prompt="a fox",
        width=832,
        height=448,
        frames=57,
        steps=8,
        negative_prompt="blurry",
    )
    command = adapter.build_command(request, _ctx(tmp_path))

    assert command[0] == str(tmp_path / "ltx")
    assert command[1] == "generate"
    assert "--distilled" in command
    assert command[command.index("--frames") + 1] == "57"
    assert command[command.index("--frame-rate") + 1] == "24"
    assert command[command.index("--negative-prompt") + 1] == "blurry"
    assert command[command.index("--output") + 1] == str(tmp_path / "out.mp4")


def test_wan_command(tmp_path: Path) -> None:
    adapter = WanAdapter(WanConfig(python="/usr/bin/python3", model_dir=tmp_path / "wan"))
    request = GenerationRequest(model="wan", mode=Mode.T2V, prompt="a fox", frames=49, steps=10)
    command = adapter.build_command(request, _ctx(tmp_path))

    assert command[:3] == ["/usr/bin/python3", "-m", "mlx_video.models.wan_2.generate"]
    assert command[command.index("--num-frames") + 1] == "49"
    assert command[command.index("--guide-scale") + 1] == "5.0"
    assert command[command.index("--output-path") + 1] == str(tmp_path / "out.mp4")


def test_progress_parsing_is_monotonic(tmp_path: Path) -> None:
    adapter = LTXAdapter(LTXConfig(executable="x", model=tmp_path))
    assert adapter.parse_progress("[Loading text encoder (Gemma)] done in 3.9s") is not None
    loaded = adapter.parse_progress("[Encoding prompt] ...")
    assert loaded is not None and loaded.fraction >= 0.05

    quarter = adapter.parse_progress("Denoising (ancestral):  25%|##  | 2/8 [00:18]")
    assert quarter is not None and 0.29 < quarter.fraction < 0.31

    half = adapter.parse_progress("Denoising (ancestral):  50%|####| 4/8 [00:35]")
    assert half is not None and half.fraction > quarter.fraction

    regressed = adapter.parse_progress("Denoising (ancestral):   0%|    | 0/8")
    assert regressed is not None and regressed.fraction >= half.fraction

    decoding = adapter.parse_progress("[Decoding video + audio + muxing] ...")
    assert decoding is not None and decoding.stage_key == "stage.decoding"

    saved = adapter.parse_progress("Saved to: out/x.mp4")
    assert saved is not None and saved.stage_key == "stage.muxing"


def test_progress_ignores_unrelated_lines(tmp_path: Path) -> None:
    adapter = LTXAdapter(LTXConfig(executable="x", model=tmp_path))
    assert adapter.parse_progress("random noise") is None


def test_progress_resets_between_jobs(tmp_path: Path) -> None:
    adapter = LTXAdapter(LTXConfig(executable="x", model=tmp_path))
    high = adapter.parse_progress("Denoising: 90%|####| 9/10")
    assert high is not None and high.fraction > 0.8

    adapter.reset_progress()
    low = adapter.parse_progress("[PROGRESS] 0% of 'loading'")
    assert low is not None and low.fraction < 0.05


def test_vpipe_progress_ignores_setup_lines(tmp_path: Path) -> None:
    adapter = _h3(tmp_path)

    # Setup lines mention decode stages long before decoding starts; matching
    # "decod" as a substring used to jump the bar to 93% during model load.
    assert (
        adapter.parse_progress(
            "[INFO] AudioVaeDecodeStage('audio-vae-decode'): minimax-h3 audio VAE loaded"
        )
        is None
    )
    assert (
        adapter.parse_progress(
            "[INFO] memory-plan: over 9 stages (vae-decode 4623 MB, audio-vae-decode 577 MB)"
        )
        is None
    )

    denoise = adapter.parse_progress("[PROGRESS] 10% of 'denoise' completed at 17:48:19 (80/800)")
    assert denoise is not None and denoise.stage_key == "stage.denoising"
    assert 0.17 < denoise.fraction < 0.19

    decode = adapter.parse_progress("[PROGRESS] 50% of 'vae decode' completed at 18:02:17 (18/36)")
    assert decode is not None and decode.stage_key == "stage.decoding"
    assert 0.94 < decode.fraction < 0.96


# ---------------------------------------------------------------- verification


def test_verify_missing_file(tmp_path: Path) -> None:
    issues = verify_video(tmp_path / "nope.mp4", 56)
    assert [item.code for item in issues] == ["output_missing"]


def test_verify_rejects_a_truncated_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = tmp_path / "out.mp4"
    output.write_bytes(b"x")
    monkeypatch.setattr(
        "siliconreel.adapters.base.probe_video",
        lambda _path, **_kwargs: MediaInfo(832, 480, 42, 1.75, 10, 24.0),
    )
    issues = verify_video(output, 56)
    assert [item.code for item in issues] == ["frame_count_mismatch"]
    assert issues[0].params["expected"] == 56
    assert issues[0].params["actual"] == 42


def test_verify_accepts_the_expected_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = tmp_path / "out.mp4"
    output.write_bytes(b"x")
    monkeypatch.setattr(
        "siliconreel.adapters.base.probe_video",
        lambda _path, **_kwargs: MediaInfo(832, 480, 56, 2.33, 10, 24.0),
    )
    assert verify_video(output, 56) == []


def test_verify_maps_probe_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = tmp_path / "out.mp4"
    output.write_bytes(b"x")

    def boom(_path: Path, **_kwargs: object) -> None:
        raise MediaError("unreadable")

    monkeypatch.setattr("siliconreel.adapters.base.probe_video", boom)
    issues = verify_video(output, 56)
    assert [item.code for item in issues] == ["output_missing"]
    assert "unreadable" in str(issues[0].params["path"])


# ------------------------------------------------------------ env and paths


def test_executable_issue_absolute_and_relative(tmp_path: Path) -> None:
    missing = executable_issue(str(tmp_path / "nope"), env_var="X")
    assert missing is not None and missing.code == "missing_binary"

    present = tmp_path / "tool"
    present.write_text("#!/bin/sh\n")
    assert executable_issue(str(present), env_var="X") is None

    assert executable_issue("definitely-not-on-path-xyz", env_var="X") is not None


def test_path_issue(tmp_path: Path) -> None:
    assert path_issue(tmp_path / "missing", env_var="X") is not None
    assert path_issue(tmp_path, env_var="X") is None


def test_env_helpers(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SR_PATH", str(tmp_path / "models"))
    monkeypatch.setenv("SR_INT", "42")
    monkeypatch.setenv("SR_INT_BAD", "nope")
    monkeypatch.setenv("SR_BOOL", "yes")
    monkeypatch.delenv("SR_STR", raising=False)

    assert env_str("SR_PATH", "x") == str(tmp_path / "models")
    assert env_str("SR_STR", "fallback") == "fallback"
    assert env_int("SR_INT", 1) == 42
    assert env_int("SR_INT_BAD", 7) == 7
    assert env_bool("SR_BOOL", False) is True
    assert env_bool("SR_STR", False) is False
