"""ffprobe wrapper: parsing, fallbacks and error mapping."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from siliconreel.media import MediaError, _parse_rate, probe_video


def _result(
    payload: object, *, code: int = 0, stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=["ffprobe"], returncode=code, stdout=json.dumps(payload), stderr=stderr
    )


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(MediaError, match="does not exist"):
        probe_video(tmp_path / "nope.mp4")


def test_probe_reads_stream_and_container(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "a.mp4"
    source.write_bytes(b"x" * 10)
    payload = {
        "streams": [
            {
                "width": 832,
                "height": 480,
                "nb_read_frames": "56",
                "r_frame_rate": "24/1",
                "duration": "2.333333",
            }
        ],
        "format": {"duration": "2.4"},
    }
    monkeypatch.setattr("siliconreel.media.subprocess.run", lambda *a, **k: _result(payload))

    info = probe_video(source)
    assert info.width == 832
    assert info.height == 480
    assert info.frames == 56
    assert info.fps == 24.0
    assert info.duration_s == pytest.approx(2.333333)
    assert info.size_bytes == 10
    assert info.resolution == "832x480"


def test_duration_falls_back_to_container(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "a.mp4"
    source.write_bytes(b"x")
    payload = {
        "streams": [{"width": 1, "height": 1, "r_frame_rate": "30000/1001"}],
        "format": {"duration": "5.0"},
    }
    monkeypatch.setattr("siliconreel.media.subprocess.run", lambda *a, **k: _result(payload))
    info = probe_video(source)
    assert info.duration_s == 5.0
    assert info.frames == 0
    assert info.fps == pytest.approx(29.97, rel=1e-3)


def test_nonzero_exit_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "a.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(
        "siliconreel.media.subprocess.run",
        lambda *a, **k: _result({}, code=1, stderr="moov atom not found"),
    )
    with pytest.raises(MediaError, match="moov atom"):
        probe_video(source)


def test_invalid_json_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "a.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(
        "siliconreel.media.subprocess.run",
        lambda *a, **k: subprocess.CompletedProcess([], 0, "not json", ""),
    )
    with pytest.raises(MediaError, match="invalid JSON"):
        probe_video(source)


def test_no_video_stream_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "a.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(
        "siliconreel.media.subprocess.run",
        lambda *a, **k: _result({"streams": []}),
    )
    with pytest.raises(MediaError, match="no video stream"):
        probe_video(source)


def test_os_error_is_wrapped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "a.mp4"
    source.write_bytes(b"x")

    def boom(*_args: object, **_kwargs: object) -> None:
        raise OSError("no ffprobe")

    monkeypatch.setattr("siliconreel.media.subprocess.run", boom)
    with pytest.raises(MediaError, match="ffprobe failed"):
        probe_video(source)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("24/1", 24.0), ("30000/1001", 29.97002997002997), ("24", 24.0), ("", 0.0), (None, 0.0)],
)
def test_parse_rate(value: object, expected: float) -> None:
    assert _parse_rate(value) == pytest.approx(expected)
