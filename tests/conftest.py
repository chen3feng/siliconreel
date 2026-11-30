"""Shared fixtures.

Tests never load model weights and never spawn a real backend. Adapters are
checked by asserting the argv they build; the worker is driven with a fake
adapter whose command exits immediately.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from siliconreel.adapters.base import RunContext
from siliconreel.db import Store
from siliconreel.host import current_platform
from siliconreel.models import GenerationRequest, Issue, Mode, ModelSpec, Progress
from siliconreel.preflight import Environment


def make_spec(**overrides: Any) -> ModelSpec:
    """A permissive spec; override only what a test is about."""
    values: dict[str, Any] = {
        "key": "fake",
        "display_name": "Fake model",
        "modes": frozenset({Mode.T2V, Mode.I2V}),
        "platforms": frozenset({current_platform()}),
        "mem_peak_gb": 1.0,
        "min_free_disk_gb": 0.0,
        "frame_step": 1,
        "frame_offset": 0,
        "min_frames": 1,
        "max_frames": 1000,
        "dim_align": 2,
        "max_width": 4096,
        "max_height": 4096,
        "est_sec_per_frame": 1.0,
    }
    values.update(overrides)
    return ModelSpec(**values)


@dataclass
class FakeAdapter:
    """Minimal ModelAdapter for orchestration tests."""

    model_spec: ModelSpec = field(default_factory=make_spec)
    issues: list[Issue] = field(default_factory=list)
    verify: list[Issue] = field(default_factory=list)
    command: list[str] = field(default_factory=lambda: [sys.executable, "-c", "pass"])
    progress: list[Progress] = field(default_factory=list)
    cwd: Path | None = None

    def spec(self) -> ModelSpec:
        return self.model_spec

    def environment_issues(self) -> list[Issue]:
        return list(self.issues)

    def build_command(self, request: GenerationRequest, context: RunContext) -> list[str]:
        return [*self.command, str(context.output_path)]

    def working_directory(self) -> Path | None:
        return self.cwd

    def parse_progress(self, line: str) -> Progress | None:
        return self.progress.pop(0) if self.progress else None

    def verify_output(self, path: Path, request: GenerationRequest) -> list[Issue]:
        return list(self.verify)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    instance = Store(tmp_path / "jobs.sqlite3")
    try:
        yield instance
    finally:
        instance.close()


@pytest.fixture
def healthy_env() -> Environment:
    return Environment(
        free_disk_gb=1000.0,
        available_memory_gb=1000.0,
        on_battery=False,
        platform=current_platform(),
        total_memory_gb=1000.0,
    )


@pytest.fixture
def request_t2v() -> GenerationRequest:
    return GenerationRequest(model="fake", mode=Mode.T2V, prompt="a red fox in snow")
