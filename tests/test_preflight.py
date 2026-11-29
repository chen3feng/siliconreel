"""Preflight: every check has a test, because each one exists for a real failure."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from siliconreel.host import Platform, current_platform
from siliconreel.models import GenerationRequest, Issue, Mode, Severity, make_issue
from siliconreel.preflight import Environment, Preflight

from .conftest import FakeAdapter, make_spec


def _preflight(adapter: FakeAdapter, env: Environment, root: Path) -> Preflight:
    return Preflight(
        {adapter.spec().key: adapter},
        disk_root=root,
        env_probe=lambda _root: env,
    )


def _codes(issues: list[Issue]) -> set[str]:
    return {item.code for item in issues}


def test_healthy_request_passes(healthy_env: Environment, tmp_path: Path) -> None:
    adapter = FakeAdapter()
    request = GenerationRequest(model="fake", mode=Mode.T2V, prompt="ok")
    assert _preflight(adapter, healthy_env, tmp_path).check(request) == []


def test_unknown_model(healthy_env: Environment, tmp_path: Path) -> None:
    preflight = Preflight({}, disk_root=tmp_path, env_probe=lambda _root: healthy_env)
    issues = preflight.check(GenerationRequest(model="nope", mode=Mode.T2V, prompt="x"))
    assert _codes(issues) == {"unknown_model"}
    assert issues[0].blocking


def test_unsupported_mode(healthy_env: Environment, tmp_path: Path) -> None:
    adapter = FakeAdapter(model_spec=make_spec(modes=frozenset({Mode.T2V})))
    request = GenerationRequest(model="fake", mode=Mode.I2V, prompt="x", image=None)
    codes = _codes(_preflight(adapter, healthy_env, tmp_path).check(request))
    assert "unsupported_mode" in codes


def test_unsupported_platform(healthy_env: Environment, tmp_path: Path) -> None:
    other = Platform.WINDOWS if current_platform() is not Platform.WINDOWS else Platform.LINUX
    adapter = FakeAdapter(model_spec=make_spec(platforms=frozenset({other})))
    request = GenerationRequest(model="fake", mode=Mode.T2V, prompt="x")
    issues = _preflight(adapter, healthy_env, tmp_path).check(request)
    assert "unsupported_platform" in _codes(issues)


def test_frame_grid_is_enforced(healthy_env: Environment, tmp_path: Path) -> None:
    adapter = FakeAdapter(model_spec=make_spec(frame_step=17, frame_offset=5, max_frames=260))
    preflight = _preflight(adapter, healthy_env, tmp_path)
    assert preflight.check(_request(frames=56)) == []
    assert "frames_rule" in _codes(preflight.check(_request(frames=57)))
    assert "frames_range" in _codes(preflight.check(_request(frames=300)))


def test_dimension_alignment_and_bounds(healthy_env: Environment, tmp_path: Path) -> None:
    adapter = FakeAdapter(model_spec=make_spec(dim_align=32, max_width=1920, max_height=1088))
    preflight = _preflight(adapter, healthy_env, tmp_path)
    assert "dim_align" in _codes(preflight.check(_request(width=830, height=480)))
    assert "dim_range" in _codes(preflight.check(_request(width=1952, height=480)))


def test_steps_seed_and_upscale_bounds(healthy_env: Environment, tmp_path: Path) -> None:
    preflight = _preflight(FakeAdapter(), healthy_env, tmp_path)
    assert "steps_range" in _codes(preflight.check(_request(steps=0)))
    assert "steps_range" in _codes(preflight.check(_request(steps=101)))
    assert "seed_range" in _codes(preflight.check(_request(seed=-1)))
    assert "upscale_unsupported" in _codes(preflight.check(_request(upscale=3)))


def test_prompt_must_not_be_empty(healthy_env: Environment, tmp_path: Path) -> None:
    preflight = _preflight(FakeAdapter(), healthy_env, tmp_path)
    assert "empty_prompt" in _codes(preflight.check(_request(prompt="   ")))


def test_prompt_length_is_bounded(healthy_env: Environment, tmp_path: Path) -> None:
    preflight = _preflight(FakeAdapter(), healthy_env, tmp_path)
    assert "prompt_too_long" in _codes(preflight.check(_request(prompt="x" * 4001)))


def test_low_disk_blocks(tmp_path: Path) -> None:
    env = Environment(1.0, 1000.0, False, current_platform())
    adapter = FakeAdapter(model_spec=make_spec(min_free_disk_gb=10.0))
    issues = _preflight(adapter, env, tmp_path).check(_request())
    assert _codes(issues) == {"low_disk"}
    assert issues[0].severity is Severity.ERROR


def test_low_memory_blocks_below_sixty_percent(tmp_path: Path) -> None:
    env = Environment(1000.0, 1.0, False, current_platform())
    adapter = FakeAdapter(model_spec=make_spec(mem_peak_gb=10.0))
    issues = _preflight(adapter, env, tmp_path).check(_request())
    assert _codes(issues) == {"low_memory"}
    assert issues[0].blocking


def test_tight_memory_only_warns(tmp_path: Path) -> None:
    env = Environment(1000.0, 8.0, False, current_platform())
    adapter = FakeAdapter(model_spec=make_spec(mem_peak_gb=10.0))
    issues = _preflight(adapter, env, tmp_path).check(_request())
    assert _codes(issues) == {"memory_tight"}
    assert not issues[0].blocking


def test_total_memory_is_the_hard_ceiling(tmp_path: Path) -> None:
    # The real H3 case: 48 GB of RAM, 26.8 GB "available" (macOS counts cache
    # as used), 49 GB peak. H3 streams weights and runs fine, so this must
    # warn, not block.
    env = Environment(1000.0, 26.8, False, current_platform(), total_memory_gb=48.0)
    adapter = FakeAdapter(model_spec=make_spec(mem_peak_gb=49.0))
    issues = _preflight(adapter, env, tmp_path).check(_request())
    assert _codes(issues) == {"memory_tight"}
    assert not issues[0].blocking


def test_battery_only_warns(tmp_path: Path) -> None:
    env = Environment(1000.0, 1000.0, True, current_platform())
    issues = _preflight(FakeAdapter(), env, tmp_path).check(_request())
    assert _codes(issues) == {"on_battery"}
    assert not issues[0].blocking


def test_i2v_requires_an_image(healthy_env: Environment, tmp_path: Path) -> None:
    preflight = _preflight(FakeAdapter(), healthy_env, tmp_path)
    issues = preflight.check(_request(mode=Mode.I2V, image=None))
    assert "image_required" in _codes(issues)


def test_i2v_missing_image_file(healthy_env: Environment, tmp_path: Path) -> None:
    preflight = _preflight(FakeAdapter(), healthy_env, tmp_path)
    issues = preflight.check(_request(mode=Mode.I2V, image=str(tmp_path / "nope.png")))
    assert "missing_image" in _codes(issues)


def test_i2v_existing_image_passes(healthy_env: Environment, tmp_path: Path) -> None:
    image = tmp_path / "first.png"
    image.write_bytes(b"not really a png")
    preflight = _preflight(FakeAdapter(), healthy_env, tmp_path)
    assert preflight.check(_request(mode=Mode.I2V, image=str(image))) == []


def test_adapter_environment_issues_are_included(healthy_env: Environment, tmp_path: Path) -> None:
    missing = make_issue("missing_binary", "issue.missing_binary", binary="vpipe", env="X")
    adapter = FakeAdapter(issues=[missing])
    issues = _preflight(adapter, healthy_env, tmp_path).check(_request())
    assert _codes(issues) == {"missing_binary"}


def _request(**overrides: Any) -> GenerationRequest:
    values: dict[str, Any] = {
        "model": "fake",
        "mode": Mode.T2V,
        "prompt": "a red fox",
    }
    values.update(overrides)
    return GenerationRequest(**values)
