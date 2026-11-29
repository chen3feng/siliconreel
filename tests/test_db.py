"""Queue semantics: claiming, progress, terminal states, recovery, assets."""

from __future__ import annotations

import time

from siliconreel.db import Store
from siliconreel.models import Asset, GenerationRequest, JobStatus, Mode


def _request(model: str = "fake") -> GenerationRequest:
    return GenerationRequest(model=model, mode=Mode.T2V, prompt="x")


def test_create_and_get(store: Store) -> None:
    job = store.create_job(_request())
    assert job.status is JobStatus.QUEUED
    assert job.progress == 0.0
    assert store.get_job(job.id) == job


def test_claim_is_fifo(store: Store) -> None:
    first = store.create_job(_request(), now=100.0)
    second = store.create_job(_request(), now=200.0)

    claimed = store.claim_next(now=300.0)
    assert claimed is not None and claimed.id == first.id
    assert claimed.status is JobStatus.PREFLIGHT
    assert claimed.attempts == 1
    assert claimed.started_at == 300.0

    assert store.claim_next() is not None
    assert store.claim_next() is None
    assert store.get_job(second.id) is not None


def test_progress_is_clamped(store: Store) -> None:
    job = store.create_job(_request())
    store.set_progress(job.id, 0.5, "stage.denoising")
    updated = store.get_job(job.id)
    assert updated is not None
    assert updated.progress == 0.5
    assert updated.stage_key == "stage.denoising"

    store.set_progress(job.id, 2.0, "stage.denoising")
    store.set_progress(job.id, -1.0, "stage.denoising")
    updated = store.get_job(job.id)
    assert updated is not None
    assert updated.progress == 0.0


def test_finish_requires_terminal_status(store: Store) -> None:
    job = store.create_job(_request())
    try:
        store.finish(job.id, JobStatus.RUNNING)
    except ValueError:
        pass
    else:  # pragma: no cover - the assertion is the point
        raise AssertionError("finish accepted a non-terminal status")


def test_finish_records_result(store: Store) -> None:
    job = store.create_job(_request())
    store.finish(job.id, JobStatus.DONE, output_path="/tmp/out.mp4", now=500.0)
    done = store.get_job(job.id)
    assert done is not None
    assert done.status is JobStatus.DONE
    assert done.output_path == "/tmp/out.mp4"
    assert done.progress == 1.0
    assert done.finished_at == 500.0


def test_requeue_clears_previous_result(store: Store) -> None:
    job = store.create_job(_request())
    store.finish(job.id, JobStatus.FAILED, error_key="error.adapter_failed")
    store.requeue(job.id)
    again = store.get_job(job.id)
    assert again is not None
    assert again.status is JobStatus.QUEUED
    assert again.error_key is None
    assert again.output_path is None
    assert again.progress == 0.0


def test_recover_marks_active_jobs_interrupted(store: Store) -> None:
    queued = store.create_job(_request())
    running = store.create_job(_request())
    store.set_status(running.id, JobStatus.RUNNING)

    assert store.recover_active_jobs(now=600.0) == 1
    recovered = store.get_job(running.id)
    assert recovered is not None
    assert recovered.status is JobStatus.INTERRUPTED
    assert recovered.error_key == "error.interrupted"
    still_queued = store.get_job(queued.id)
    assert still_queued is not None
    assert still_queued.status is JobStatus.QUEUED


def test_counts_and_active_job(store: Store) -> None:
    store.create_job(_request())
    running = store.create_job(_request())
    store.set_status(running.id, JobStatus.RUNNING)

    assert store.counts() == {"queued": 1, "running": 1}
    active = store.active_job()
    assert active is not None and active.id == running.id


def test_assets_are_scoped_to_job(store: Store) -> None:
    job = store.create_job(_request())
    other = store.create_job(_request())
    asset = Asset(
        id="a1",
        job_id=job.id,
        kind="video",
        path="/tmp/a.mp4",
        width=832,
        height=480,
        frames=56,
        duration_s=2.3,
        size_bytes=1234,
        created_at=time.time(),
    )
    store.add_asset(asset)

    assert store.list_assets(job.id) == [asset]
    assert store.list_assets(other.id) == []
    assert store.get_asset("a1") == asset
    assert store.get_asset("missing") is None


def test_list_jobs_filters_and_orders(store: Store) -> None:
    older = store.create_job(_request(), now=1.0)
    newer = store.create_job(_request(), now=2.0)
    store.finish(older.id, JobStatus.DONE)

    everything = store.list_jobs()
    assert [job.id for job in everything] == [newer.id, older.id]

    only_done = store.list_jobs(status=JobStatus.DONE)
    assert [job.id for job in only_done] == [older.id]

    page = store.list_jobs(limit=1, offset=1)
    assert [job.id for job in page] == [older.id]
