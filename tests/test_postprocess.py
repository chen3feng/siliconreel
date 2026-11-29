"""Upscaling: command shape, the forced 4x scale, and the missing-binary path."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from siliconreel.media import MediaInfo
from siliconreel.postprocess import UpscaleConfig, upscale_video


def _fake_binary(tmp_path: Path) -> Path:
    binary = tmp_path / "realesrgan-ncnn-vulkan"
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    return binary


def test_upscale_builds_three_steps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "in.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(
        "siliconreel.postprocess.probe_video",
        lambda _path: MediaInfo(832, 480, 56, 2.33, 10, 24.0),
    )
    calls: list[tuple[list[str], Path | None]] = []

    def runner(command: Sequence[str], cwd: Path | None) -> None:
        calls.append((list(command), cwd))

    config = UpscaleConfig(binary=_fake_binary(tmp_path))
    result = upscale_video(source, tmp_path / "out.mp4", factor=2, config=config, runner=runner)

    assert result == tmp_path / "out.mp4"
    assert len(calls) == 3

    extract, upscale, encode = calls
    assert extract[0][0] == "ffmpeg"
    assert extract[1] is None

    assert upscale[1] == (tmp_path / "realesrgan-ncnn-vulkan").resolve().parent
    scale_index = upscale[0].index("-s")
    assert upscale[0][scale_index + 1] == "4", "x4plus must always run at 4x"
    assert upscale[0][upscale[0].index("-n") + 1] == "realesrgan-x4plus"

    assert any("scale=1664:960" in part for part in encode[0])
    assert "-map" in encode[0]


def test_upscale_rejects_a_missing_binary(tmp_path: Path) -> None:
    source = tmp_path / "in.mp4"
    source.write_bytes(b"x")
    config = UpscaleConfig(binary=tmp_path / "does-not-exist")
    with pytest.raises(RuntimeError, match="upscaler unavailable"):
        upscale_video(source, tmp_path / "out.mp4", config=config)


def test_upscale_rejects_bad_factor(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        upscale_video(tmp_path / "in.mp4", tmp_path / "out.mp4", factor=0)


def test_upscale_surfaces_runner_failures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "in.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(
        "siliconreel.postprocess.probe_video",
        lambda _path: MediaInfo(832, 480, 56, 2.33, 10, 24.0),
    )

    def failing(_command: Sequence[str], _cwd: Path | None) -> None:
        raise RuntimeError("boom")

    config = UpscaleConfig(binary=_fake_binary(tmp_path))
    with pytest.raises(RuntimeError, match="boom"):
        upscale_video(source, tmp_path / "out.mp4", config=config, runner=failing)
