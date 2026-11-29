"""Frame-grid and dimension rules, plus request serialisation."""

from __future__ import annotations

from typing import Any

from siliconreel.models import GenerationRequest, Mode, ModelSpec, Severity, make_issue


def test_h3_frame_grid_accepts_17n_plus_5() -> None:
    spec = _spec()
    for frames in (5, 22, 56, 124, 260):
        assert spec.frames_valid(frames), frames
    for frames in (0, 4, 23, 57, 261):
        assert not spec.frames_valid(frames), frames


def test_ltx_frame_grid_accepts_8n_plus_1() -> None:
    spec = _spec(frame_step=8, frame_offset=1, min_frames=9, max_frames=257)
    assert spec.frames_valid(57)
    assert spec.frames_valid(121)
    assert not spec.frames_valid(56)


def test_dimensions_must_be_aligned() -> None:
    spec = _spec(dim_align=32, max_width=1920, max_height=1088)
    assert spec.dimensions_valid(832, 480)
    assert not spec.dimensions_valid(830, 480)
    assert not spec.dimensions_valid(1920, 1120)


def test_request_round_trips_through_dict() -> None:
    request = GenerationRequest(
        model="h3",
        mode=Mode.I2V,
        prompt="a face in profile",
        width=832,
        height=480,
        frames=56,
        steps=16,
        seed=7,
        negative_prompt="blurry",
        image="/tmp/first.png",
        upscale=2,
        extra={"note": "x"},
    )
    restored = GenerationRequest.from_dict(request.to_dict())
    assert restored == request
    assert restored.mode is Mode.I2V


def test_issue_blocks_only_on_error() -> None:
    assert make_issue("x", "issue.empty_prompt").blocking
    warning = make_issue("x", "issue.empty_prompt", severity=Severity.WARNING)
    assert not warning.blocking


def _spec(**overrides: Any) -> ModelSpec:
    values: dict[str, Any] = {
        "key": "h3",
        "display_name": "MiniMax-H3",
        "modes": frozenset({Mode.T2V}),
        "platforms": frozenset(),
        "mem_peak_gb": 49.0,
        "min_free_disk_gb": 8.0,
        "frame_step": 17,
        "frame_offset": 5,
        "min_frames": 5,
        "max_frames": 260,
        "dim_align": 32,
        "max_width": 1920,
        "max_height": 1088,
        "est_sec_per_frame": 18.5,
    }
    values.update(overrides)
    return ModelSpec(**values)
