"""The serial job worker.

One job at a time, deliberately: H3 peaks near 49 GB on a 48 GB machine, so
concurrency would only swap. The worker owns the whole lifecycle — preflight,
backend subprocess, verification, optional upscaling, asset indexing — and
writes progress to SQLite so the HTTP layer stays stateless.

Crash safety: jobs are claimed before preflight, and the process marks anything
still ``preflight``/``running``/``postprocess`` as ``interrupted`` on startup.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from siliconreel.adapters.base import ModelAdapter, RunContext
from siliconreel.db import Store
from siliconreel.host import PowerKeeper, subprocess_creation_flags
from siliconreel.media import MediaError, probe_video
from siliconreel.models import Asset, Job, JobStatus
from siliconreel.postprocess import UpscaleConfig, upscale_video
from siliconreel.preflight import Preflight

PowerKeeperFactory = Callable[[], AbstractContextManager[Any]]


@dataclass(slots=True)
class WorkerConfig:
    """Tuning knobs for queue polling and progress writes."""

    poll_interval_s: float = 2.0
    progress_interval_s: float = 2.0
    keep_awake: bool = True


class Worker:
    """Runs queued jobs in order, one at a time."""

    def __init__(
        self,
        store: Store,
        adapters: Mapping[str, ModelAdapter],
        preflight: Preflight,
        *,
        output_dir: Path,
        work_dir: Path,
        upscale: UpscaleConfig | None = None,
        config: WorkerConfig | None = None,
        power_keeper: PowerKeeperFactory | None = None,
    ) -> None:
        self._store = store
        self._adapters = adapters
        self._preflight = preflight
        self._output_dir = output_dir
        self._work_dir = work_dir
        self._upscale = upscale
        self._config = config or WorkerConfig()
        if power_keeper is not None:
            self._power_keeper = power_keeper
        elif self._config.keep_awake:
            self._power_keeper = lambda: PowerKeeper(enabled=True)
        else:
            self._power_keeper = lambda: PowerKeeper(enabled=False)
        self._processes: dict[str, asyncio.subprocess.Process] = {}
        self._cancelled: set[str] = set()

    # ------------------------------------------------------------- lifecycle

    async def run_forever(self, stop: asyncio.Event) -> None:
        """Poll the queue until ``stop`` is set."""
        while not stop.is_set():
            job = await self.process_next()
            if job is not None:
                continue
            try:
                await asyncio.wait_for(stop.wait(), timeout=self._config.poll_interval_s)
            except TimeoutError:
                continue

    async def drain(self) -> int:
        """Process queued jobs until the queue is empty; return how many ran."""
        completed = 0
        while True:
            job = await self.process_next()
            if job is None:
                return completed
            completed += 1

    async def shutdown(self) -> None:
        """Terminate any backend still running.

        Called from the app lifespan before the worker task is cancelled, so a
        server stop does not leave an orphaned 49 GB process behind.
        """
        for job_id, process in list(self._processes.items()):
            self._cancelled.add(job_id)
            with suppress(ProcessLookupError):
                process.terminate()
        for process in list(self._processes.values()):
            with suppress(ProcessLookupError, asyncio.TimeoutError):
                await asyncio.wait_for(process.wait(), timeout=10)

    async def process_next(self) -> Job | None:
        """Claim and run the oldest queued job, or return ``None``."""
        job = self._store.claim_next()
        if job is None:
            return None
        try:
            await self._run(job)
        except Exception as error:
            self._append_log(job.id, f"worker error: {error!r}")
            self._store.finish(
                job.id,
                JobStatus.FAILED,
                error_key="error.internal",
                error_detail=str(error),
            )
        return self._store.get_job(job.id)

    async def cancel(self, job_id: str) -> bool:
        """Terminate a running job or cancel a queued one."""
        process = self._processes.get(job_id)
        if process is not None:
            self._cancelled.add(job_id)
            process.terminate()
            await self._cancel_hook(job_id)
            return True
        job = self._store.get_job(job_id)
        if job is not None and job.status is JobStatus.QUEUED:
            self._store.finish(
                job_id,
                JobStatus.FAILED,
                error_key="error.cancelled",
                error_detail="cancelled before start",
            )
            return True
        return False

    async def _cancel_hook(self, job_id: str) -> None:
        """Let a backend undo work its killed process left behind.

        ``TerminateProcess`` on Windows runs no code in the child, so a backend
        that delegates the real render to a server (ComfyUI) cannot clean up
        from inside its runner. The adapter gets the chance here instead.
        """
        job = self._store.get_job(job_id)
        if job is None:
            return
        adapter = self._adapters.get(job.request.model)
        hook = getattr(adapter, "cancel_hook", None)
        if hook is None:
            return
        context = RunContext(
            output_path=self._output_dir / f"{job_id}.mp4",
            work_dir=self._work_dir,
        )
        with suppress(Exception):
            await asyncio.to_thread(hook, context)

    def log_path(self, job_id: str) -> Path:
        """Where the backend's stdout/stderr for ``job_id`` is written."""
        return self._work_dir / f"{job_id}.log"

    # ---------------------------------------------------------------- stages

    async def _run(self, job: Job) -> None:
        adapter = self._adapters.get(job.request.model)
        if adapter is None:
            self._store.finish(
                job.id,
                JobStatus.FAILED,
                error_key="error.internal",
                error_detail=f"no adapter for model {job.request.model!r}",
            )
            return

        # The parser refuses to move backwards, so a shared adapter would
        # otherwise start every job after the first at the previous fraction.
        reset = getattr(adapter, "reset_progress", None)
        if reset is not None:
            reset()

        issues = self._preflight.check(job.request)
        blocking = [item for item in issues if item.blocking]
        if blocking:
            detail = ", ".join(sorted({item.code for item in blocking}))
            self._append_log(job.id, f"preflight blocked: {detail}")
            self._store.finish(
                job.id,
                JobStatus.BLOCKED,
                error_key="error.blocked",
                error_detail=detail,
            )
            return
        for warning in issues:
            self._append_log(job.id, f"preflight warning: {warning.code}")

        output = self._output_dir / f"{job.id}.mp4"
        output.parent.mkdir(parents=True, exist_ok=True)
        context = RunContext(output_path=output, work_dir=self._work_dir)
        command = adapter.build_command(job.request, context)

        self._store.set_status(job.id, JobStatus.RUNNING)
        self._append_log(job.id, "$ " + " ".join(command))
        returncode = await self._execute(job, command, adapter)

        if job.id in self._cancelled:
            self._cancelled.discard(job.id)
            self._store.finish(
                job.id,
                JobStatus.FAILED,
                error_key="error.cancelled",
                error_detail=f"terminated by user (exit code {returncode})",
            )
            return

        if returncode != 0:
            self._store.finish(
                job.id,
                JobStatus.FAILED,
                error_key="error.adapter_failed",
                error_detail=f"exit code {returncode}; see {self.log_path(job.id)}",
            )
            return

        problems = adapter.verify_output(output, job.request)
        if any(item.blocking for item in problems):
            self._store.finish(
                job.id,
                JobStatus.FAILED,
                error_key="error.verify_failed",
                error_detail=", ".join(f"{item.code}: {item.params}" for item in problems),
            )
            return

        final: Path | None = output
        if job.request.upscale > 1:
            final = await self._upscale_output(job, output, adapter)
            if final is None:
                return
        assert final is not None
        self._index_asset(job, final)

    async def _upscale_output(
        self,
        job: Job,
        output: Path,
        adapter: ModelAdapter,
    ) -> Path | None:
        self._store.set_status(job.id, JobStatus.POSTPROCESS)
        self._store.set_progress(job.id, 0.98, "stage.upscaling")
        target = output.with_name(f"{output.stem}_{job.request.upscale}x.mp4")
        try:
            await asyncio.to_thread(
                upscale_video,
                output,
                target,
                factor=job.request.upscale,
                config=self._upscale or UpscaleConfig.from_env(),
                log=lambda message: self._append_log(job.id, message),
            )
        except Exception as error:
            self._append_log(job.id, f"upscale failed: {error}")
            self._store.finish(
                job.id,
                JobStatus.FAILED,
                error_key="error.adapter_failed",
                error_detail=f"upscale failed: {error}",
            )
            return None

        problems = adapter.verify_output(target, job.request)
        if any(item.blocking for item in problems):
            self._store.finish(
                job.id,
                JobStatus.FAILED,
                error_key="error.verify_failed",
                error_detail=", ".join(item.code for item in problems),
            )
            return None
        return target

    def _index_asset(self, job: Job, path: Path) -> None:
        try:
            info = probe_video(path)
        except MediaError as error:
            self._store.finish(
                job.id,
                JobStatus.FAILED,
                error_key="error.verify_failed",
                error_detail=str(error),
            )
            return
        self._store.add_asset(
            Asset(
                id=uuid.uuid4().hex,
                job_id=job.id,
                kind="video",
                path=str(path),
                width=info.width,
                height=info.height,
                frames=info.frames,
                duration_s=info.duration_s,
                size_bytes=info.size_bytes,
                created_at=time.time(),
            )
        )
        self._store.finish(job.id, JobStatus.DONE, output_path=str(path))

    async def _execute(
        self,
        job: Job,
        command: list[str],
        adapter: ModelAdapter,
    ) -> int:
        log_path = self.log_path(job.id)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        last_progress = 0.0
        with log_path.open("a", encoding="utf-8") as log:
            log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} {job.id} ===\n")
            log.flush()
            with self._power_keeper():
                process = await asyncio.create_subprocess_exec(
                    *command,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    cwd=str(adapter.working_directory() or self._work_dir),
                    creationflags=subprocess_creation_flags(),
                )
                self._processes[job.id] = process
                try:
                    assert process.stdout is not None
                    async for raw in process.stdout:
                        line = raw.decode("utf-8", "replace").rstrip("\r\n")
                        if line:
                            log.write(line + "\n")
                            log.flush()
                        progress = adapter.parse_progress(line)
                        now = time.monotonic()
                        if (
                            progress is not None
                            and now - last_progress >= self._config.progress_interval_s
                        ):
                            self._store.set_progress(job.id, progress.fraction, progress.stage_key)
                            last_progress = now
                    return await process.wait()
                except asyncio.CancelledError:
                    with suppress(ProcessLookupError):
                        process.terminate()
                    raise
                finally:
                    self._processes.pop(job.id, None)

    def _append_log(self, job_id: str, message: str) -> None:
        path = self.log_path(job_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%H:%M:%S')} {message}\n")
