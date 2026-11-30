"""Worker lifecycle with a fake adapter: done, blocked, failed, cancelled."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from siliconreel.db import Store
from siliconreel.host import current_platform
from siliconreel.media import MediaInfo
from siliconreel.models import GenerationRequest, JobStatus, Mode, Severity, make_issue
from siliconreel.preflight import Environment, Preflight
from siliconreel.worker import Worker, WorkerConfig

from .conftest import FakeAdapter, make_spec


def _worker(
    store: Store,
    adapter: FakeAdapter,
    tmp_path: Path,
    env: Environment,
) -> Worker:
    preflight = Preflight(
        {adapter.spec().key: adapter},
        disk_root=tmp_path,
        env_probe=lambda _root: env,
    )
    return Worker(
        store,
        {adapter.spec().key: adapter},
        preflight,
        output_dir=tmp_path / "outputs",
        work_dir=tmp_path / "work",
        config=WorkerConfig(poll_interval_s=0.01, progress_interval_s=0.0, keep_awake=False),
    )


def _request(**overrides: Any) -> GenerationRequest:
    values: dict[str, Any] = {"model": "fake", "mode": Mode.T2V, "prompt": "a fox"}
    values.update(overrides)
    return GenerationRequest(**values)


@dataclass
class _ResettingAdapter(FakeAdapter):
    """Records the per-job progress reset the worker is expected to trigger."""

    reset_calls: int = 0

    def reset_progress(self) -> None:
        self.reset_calls += 1


async def test_worker_resets_progress_before_each_job(
    store: Store,
    tmp_path: Path,
    healthy_env: Environment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _ResettingAdapter()
    monkeypatch.setattr(
        "siliconreel.worker.probe_video",
        lambda _path: MediaInfo(832, 480, 56, 2.33, 4096, 24.0),
    )
    store.create_job(_request())

    result = await _worker(store, adapter, tmp_path, healthy_env).process_next()

    assert result is not None and result.status is JobStatus.DONE
    assert adapter.reset_calls == 1


async def test_success_indexes_an_asset(
    store: Store,
    tmp_path: Path,
    healthy_env: Environment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = FakeAdapter()
    monkeypatch.setattr(
        "siliconreel.worker.probe_video",
        lambda _path: MediaInfo(832, 480, 56, 2.33, 4096, 24.0),
    )
    job = store.create_job(_request())

    result = await _worker(store, adapter, tmp_path, healthy_env).process_next()

    assert result is not None and result.id == job.id
    assert result.status is JobStatus.DONE
    assert result.progress == 1.0
    assert result.output_path == str(tmp_path / "outputs" / f"{job.id}.mp4")

    assets = store.list_assets(job.id)
    assert len(assets) == 1
    assert assets[0].frames == 56
    assert assets[0].width == 832


async def test_backend_runs_in_the_adapter_directory(
    store: Store,
    tmp_path: Path,
    healthy_env: Environment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend_dir = tmp_path / "backend"
    backend_dir.mkdir()
    adapter = FakeAdapter(
        command=[sys.executable, "-c", "import os; print(os.getcwd())"],
        cwd=backend_dir,
    )
    monkeypatch.setattr(
        "siliconreel.worker.probe_video",
        lambda _path: MediaInfo(832, 480, 56, 2.33, 4096, 24.0),
    )
    job = store.create_job(_request())

    result = await _worker(store, adapter, tmp_path, healthy_env).process_next()

    assert result is not None and result.status is JobStatus.DONE
    log = (tmp_path / "work" / f"{job.id}.log").read_text()
    printed = Path(log.strip().splitlines()[-1])
    assert printed.resolve() == backend_dir.resolve()


async def test_blocked_job_never_runs(store: Store, tmp_path: Path) -> None:
    env = Environment(
        free_disk_gb=1.0,
        available_memory_gb=1000.0,
        on_battery=False,
        platform=current_platform(),
    )
    adapter = FakeAdapter(model_spec=make_spec(min_free_disk_gb=10.0))
    store.create_job(_request())

    result = await _worker(store, adapter, tmp_path, env).process_next()

    assert result is not None
    assert result.status is JobStatus.BLOCKED
    assert result.error_key == "error.blocked"


async def test_nonzero_exit_fails_the_job(
    store: Store, tmp_path: Path, healthy_env: Environment
) -> None:
    adapter = FakeAdapter(command=[sys.executable, "-c", "import sys; sys.exit(3)"])
    store.create_job(_request())

    result = await _worker(store, adapter, tmp_path, healthy_env).process_next()

    assert result is not None
    assert result.status is JobStatus.FAILED
    assert result.error_key == "error.adapter_failed"
    assert "exit code 3" in (result.error_detail or "")


async def test_verification_failure_fails_the_job(
    store: Store, tmp_path: Path, healthy_env: Environment
) -> None:
    adapter = FakeAdapter(
        verify=[
            make_issue(
                "frame_count_mismatch",
                "issue.frame_count_mismatch",
                severity=Severity.ERROR,
                expected=56,
                actual=42,
            )
        ]
    )
    store.create_job(_request())

    result = await _worker(store, adapter, tmp_path, healthy_env).process_next()

    assert result is not None
    assert result.status is JobStatus.FAILED
    assert result.error_key == "error.verify_failed"


async def test_cancel_queued_job(store: Store, tmp_path: Path, healthy_env: Environment) -> None:
    adapter = FakeAdapter()
    worker = _worker(store, adapter, tmp_path, healthy_env)
    job = store.create_job(_request())

    assert await worker.cancel(job.id) is True
    cancelled = store.get_job(job.id)
    assert cancelled is not None
    assert cancelled.status is JobStatus.FAILED
    assert cancelled.error_key == "error.cancelled"
    assert await worker.cancel(job.id) is False


async def test_cancel_unknown_job_returns_false(
    store: Store, tmp_path: Path, healthy_env: Environment
) -> None:
    assert await _worker(store, FakeAdapter(), tmp_path, healthy_env).cancel("nope") is False


async def test_unknown_model_fails_cleanly(
    store: Store, tmp_path: Path, healthy_env: Environment
) -> None:
    preflight = Preflight({}, disk_root=tmp_path, env_probe=lambda _root: healthy_env)
    worker = Worker(
        store,
        {},
        preflight,
        output_dir=tmp_path / "outputs",
        work_dir=tmp_path / "work",
        config=WorkerConfig(keep_awake=False),
    )
    store.create_job(_request())

    result = await worker.process_next()
    assert result is not None
    assert result.status is JobStatus.FAILED
    assert result.error_key == "error.internal"


async def test_progress_is_persisted(
    store: Store, tmp_path: Path, healthy_env: Environment, monkeypatch: pytest.MonkeyPatch
) -> None:
    from siliconreel.models import Progress

    adapter = FakeAdapter(
        progress=[Progress(0.42, "stage.denoising")],
        command=[sys.executable, "-c", "print('Denoising 50%')"],
    )
    monkeypatch.setattr(
        "siliconreel.worker.probe_video",
        lambda _path: MediaInfo(832, 480, 56, 2.33, 4096, 24.0),
    )
    recorded: list[tuple[object, ...]] = []
    original = store.set_progress

    def recording_set_progress(*args: object, **kwargs: object) -> None:
        recorded.append(args)
        original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(store, "set_progress", recording_set_progress)
    store.create_job(_request())

    await _worker(store, adapter, tmp_path, healthy_env).process_next()

    assert any(args[1] == 0.42 for args in recorded)


async def test_upscale_success(
    store: Store, tmp_path: Path, healthy_env: Environment, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_upscale(
        source: Path,
        destination: Path,
        *,
        factor: int = 2,
        config: object = None,
        runner: object = None,
        log: object = None,
    ) -> Path:
        destination.write_bytes(b"x")
        return destination

    monkeypatch.setattr("siliconreel.worker.upscale_video", fake_upscale)
    monkeypatch.setattr(
        "siliconreel.worker.probe_video",
        lambda _path: MediaInfo(1664, 960, 56, 2.33, 8192, 24.0),
    )
    store.create_job(_request(upscale=2))

    result = await _worker(store, FakeAdapter(), tmp_path, healthy_env).process_next()

    assert result is not None
    assert result.status is JobStatus.DONE
    assert (result.output_path or "").endswith("_2x.mp4")


async def test_upscale_failure_fails_the_job(
    store: Store, tmp_path: Path, healthy_env: Environment, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("upscaler exploded")

    monkeypatch.setattr("siliconreel.worker.upscale_video", failing)
    store.create_job(_request(upscale=2))

    result = await _worker(store, FakeAdapter(), tmp_path, healthy_env).process_next()

    assert result is not None
    assert result.status is JobStatus.FAILED
    assert "upscaler exploded" in (result.error_detail or "")


async def test_shutdown_without_children(
    store: Store, tmp_path: Path, healthy_env: Environment
) -> None:
    await _worker(store, FakeAdapter(), tmp_path, healthy_env).shutdown()


async def test_drain_processes_everything(
    store: Store,
    tmp_path: Path,
    healthy_env: Environment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "siliconreel.worker.probe_video",
        lambda _path: MediaInfo(832, 480, 56, 2.33, 4096, 24.0),
    )
    for _ in range(3):
        store.create_job(_request())

    assert await _worker(store, FakeAdapter(), tmp_path, healthy_env).drain() == 3
    assert store.counts() == {"done": 3}
