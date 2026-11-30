"""The Windows ComfyUI runner builds the graph recorded in the docs.

The tool is a script, not a package: ``tools/h3-comfy`` is not importable, so
it is loaded by path with ``runpy``.
"""

from __future__ import annotations

import argparse
import runpy
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "h3-comfy" / "run_h3.py"
_NAMESPACE = runpy.run_path(str(TOOL), run_name="run_h3_under_test")

build_prompt = cast(Callable[[argparse.Namespace], dict[str, Any]], _NAMESPACE["build_prompt"])
validate_size = cast(Callable[[int, int, int], str | None], _NAMESPACE["validate_size"])


def _args(**overrides: Any) -> argparse.Namespace:
    values: dict[str, Any] = {
        "prompt": "a fox",
        "t2v": True,
        "first": "first.png",
        "last": "last.png",
        "width": 608,
        "height": 352,
        "length": 124,
        "steps": 20,
        "seed": 42,
        "prefix": "test",
        "lora": None,
        "lora_strength": 1.0,
        "spectrum_debug": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def test_t2v_graph_matches_the_documented_workflow() -> None:
    graph = build_prompt(_args())

    assert graph["1"]["inputs"]["unet_name"] == "minimax_h3_fl2va_pruned_w4a8_mixed.safetensors"
    assert graph["6"]["inputs"]["shift_video"] == 12.0
    assert graph["6"]["inputs"]["shift_audio"] == 3.0
    assert graph["10"]["inputs"]["sampler_name"] == "euler"
    assert graph["11"]["inputs"]["scheduler"] == "simple"
    assert graph["8"]["inputs"]["width"] == 608
    assert graph["8"]["inputs"]["length"] == 124
    assert "first_frame" not in graph["8"]["inputs"]
    assert "17" not in graph and "18" not in graph
    assert graph["5"]["inputs"]["model"] == ["1", 0]


def test_i2v_adds_the_keyframes() -> None:
    graph = build_prompt(_args(t2v=False))

    assert graph["8"]["inputs"]["first_frame"] == ["17", 0]
    assert graph["8"]["inputs"]["last_frame"] == ["18", 0]
    assert graph["17"]["inputs"]["image"] == "first.png"
    assert graph["18"]["inputs"]["image"] == "last.png"


def test_lora_sits_between_the_unet_and_the_attention_backend() -> None:
    graph = build_prompt(_args(lora="acc.safetensors"))

    assert graph["19"]["inputs"]["model"] == ["1", 0]
    assert graph["19"]["inputs"]["lora_name"] == "acc.safetensors"
    assert graph["5"]["inputs"]["model"] == ["19", 0]


@pytest.mark.parametrize("length", [5, 22, 124, 158])
def test_frame_counts_on_the_grid_are_accepted(length: int) -> None:
    assert validate_size(length, 608, 352) is None


@pytest.mark.parametrize("length", [1, 100, 125])
def test_frame_counts_off_the_grid_are_rejected(length: int) -> None:
    problem = validate_size(length, 608, 352)
    assert problem is not None and "17n+5" in problem


def test_dimensions_must_align_to_32() -> None:
    problem = validate_size(124, 600, 352)
    assert problem is not None and "32" in problem
