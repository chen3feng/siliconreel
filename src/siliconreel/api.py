"""HTTP API for the local UI and CLI.

The API is deliberately language-neutral: it returns message *keys* plus
rendered ``message`` fields in the negotiated locale. Locale resolution is
``?lang=`` → ``Accept-Language`` → OS environment → English, so the UI follows
the system language unless the user overrides it.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from siliconreel import __version__
from siliconreel.adapters.base import ModelAdapter
from siliconreel.db import Store
from siliconreel.host import describe_host
from siliconreel.i18n import (
    SUPPORTED_LOCALES,
    catalog,
    detect_locale,
    normalize_locale,
    translate,
)
from siliconreel.models import GenerationRequest, Issue, Job, JobStatus, Mode
from siliconreel.preflight import Preflight
from siliconreel.settings import Settings
from siliconreel.worker import Worker

MAX_LOG_BYTES = 256 * 1024
WEB_DIR = Path(__file__).parent / "web"


class JobCreate(BaseModel):
    """Request body for creating or validating a job."""

    model_config = ConfigDict(extra="forbid")

    model: str = Field(description="Backend key: h3, ltx, wan or h3-comfy.")
    mode: Mode = Mode.T2V
    prompt: str = ""
    width: int = 832
    height: int = 480
    frames: int = 56
    steps: int = 16
    seed: int = 6
    negative_prompt: str = ""
    image: str | None = None
    upscale: int = 1

    def to_request(self) -> GenerationRequest:
        return GenerationRequest(
            model=self.model,
            mode=self.mode,
            prompt=self.prompt,
            width=self.width,
            height=self.height,
            frames=self.frames,
            steps=self.steps,
            seed=self.seed,
            negative_prompt=self.negative_prompt,
            image=self.image,
            upscale=self.upscale,
        )


def request_locale(request: Request, lang: str | None = None) -> str:
    """Negotiate the response language for one request."""
    explicit = normalize_locale(lang)
    if explicit is not None:
        return explicit
    header = request.headers.get("accept-language", "")
    for part in header.split(","):
        candidate = normalize_locale(part.split(";", 1)[0])
        if candidate is not None:
            return candidate
    return detect_locale()


def render_issue(item: Issue, locale: str) -> dict[str, Any]:
    """Serialise an issue with a human-readable message in ``locale``."""
    payload = item.to_dict()
    payload["message"] = translate(item.message_key, locale=locale, **item.params)
    return payload


def job_payload(job: Job, store: Store, locale: str) -> dict[str, Any]:
    """Serialise a job with localized labels and its assets."""
    payload = job.to_dict()
    payload["status_label"] = translate(f"status.{job.status.value}", locale=locale)
    if job.error_key:
        payload["error_message"] = translate(
            job.error_key,
            locale=locale,
            detail=job.error_detail or "",
        )
    payload["assets"] = [asset.to_dict() for asset in store.list_assets(job.id)]
    return payload


def create_app(
    *,
    store: Store,
    worker: Worker,
    adapters: Mapping[str, ModelAdapter],
    preflight: Preflight,
    settings: Settings,
    start_worker: bool = True,
) -> FastAPI:
    """Build the FastAPI application."""
    stop = asyncio.Event()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        task: asyncio.Task[None] | None = None
        if start_worker:
            task = asyncio.create_task(worker.run_forever(stop), name="siliconreel-worker")
        try:
            yield
        finally:
            stop.set()
            await worker.shutdown()
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(
        title="SiliconReel",
        version=__version__,
        description="Local video generation for Apple Silicon.",
        lifespan=lifespan,
    )
    app.state.store = store
    app.state.worker = worker
    app.state.settings = settings

    # ------------------------------------------------------------ meta

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html", media_type="text/html")

    # The UI is a handful of static files with no build step; serving them from
    # the package keeps ``pip install`` and ``git clone`` byte-identical.
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/api/v1/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/api/v1/system")
    async def system(request: Request, lang: str | None = Query(default=None)) -> dict[str, Any]:
        locale = request_locale(request, lang)
        return {
            "host": describe_host(),
            "counts": store.counts(),
            "active_job": None
            if (active := store.active_job()) is None
            else job_payload(active, store, locale),
            "data_dir": str(settings.data_dir),
            "output_dir": str(settings.output_path),
        }

    @app.get("/api/v1/locales")
    async def locales() -> dict[str, Any]:
        return {"supported": list(SUPPORTED_LOCALES), "default": detect_locale()}

    @app.get("/api/v1/locales/{locale}")
    async def locale_catalog(locale: str) -> dict[str, str]:
        normalized = normalize_locale(locale)
        if normalized is None or normalized not in SUPPORTED_LOCALES:
            raise HTTPException(status_code=404, detail=translate("api.not_found"))
        return catalog(normalized)

    @app.get("/api/v1/models")
    async def models(request: Request, lang: str | None = Query(default=None)) -> dict[str, Any]:
        locale = request_locale(request, lang)
        return {"models": [_model_payload(adapter, locale) for adapter in adapters.values()]}

    # ------------------------------------------------------------ jobs

    @app.post("/api/v1/jobs", status_code=202)
    async def create_job(
        body: JobCreate,
        request: Request,
        lang: str | None = Query(default=None),
    ) -> dict[str, Any]:
        locale = request_locale(request, lang)
        job = store.create_job(body.to_request())
        return job_payload(job, store, locale)

    @app.post("/api/v1/preflight")
    async def check_job(
        body: JobCreate,
        request: Request,
        lang: str | None = Query(default=None),
    ) -> dict[str, Any]:
        locale = request_locale(request, lang)
        issues = preflight.check(body.to_request())
        return {
            "ok": not any(item.blocking for item in issues),
            "issues": [render_issue(item, locale) for item in issues],
        }

    @app.get("/api/v1/jobs")
    async def list_jobs(
        request: Request,
        status: JobStatus | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        lang: str | None = Query(default=None),
    ) -> dict[str, Any]:
        locale = request_locale(request, lang)
        jobs = store.list_jobs(status=status, limit=limit, offset=offset)
        return {
            "jobs": [job_payload(job, store, locale) for job in jobs],
            "counts": store.counts(),
        }

    @app.get("/api/v1/jobs/{job_id}")
    async def get_job(
        job_id: str,
        request: Request,
        lang: str | None = Query(default=None),
    ) -> dict[str, Any]:
        locale = request_locale(request, lang)
        job = store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=translate("api.not_found", locale=locale))
        return job_payload(job, store, locale)

    @app.post("/api/v1/jobs/{job_id}/cancel")
    async def cancel_job(
        job_id: str,
        request: Request,
        lang: str | None = Query(default=None),
    ) -> dict[str, Any]:
        locale = request_locale(request, lang)
        job = store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=translate("api.not_found", locale=locale))
        if not await worker.cancel(job_id):
            raise HTTPException(
                status_code=409,
                detail=translate(
                    "api.job_not_cancellable",
                    locale=locale,
                    id=job_id,
                    status=translate(f"status.{job.status.value}", locale=locale),
                ),
            )
        updated = store.get_job(job_id)
        assert updated is not None
        return job_payload(updated, store, locale)

    @app.post("/api/v1/jobs/{job_id}/retry")
    async def retry_job(
        job_id: str,
        request: Request,
        lang: str | None = Query(default=None),
    ) -> dict[str, Any]:
        locale = request_locale(request, lang)
        job = store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=translate("api.not_found", locale=locale))
        if not job.status.terminal:
            raise HTTPException(
                status_code=409,
                detail=translate(
                    "api.job_not_cancellable",
                    locale=locale,
                    id=job_id,
                    status=translate(f"status.{job.status.value}", locale=locale),
                ),
            )
        store.requeue(job_id)
        updated = store.get_job(job_id)
        assert updated is not None
        return job_payload(updated, store, locale)

    @app.get("/api/v1/jobs/{job_id}/assets")
    async def job_assets(job_id: str) -> dict[str, Any]:
        if store.get_job(job_id) is None:
            raise HTTPException(status_code=404, detail=translate("api.not_found"))
        return {"assets": [asset.to_dict() for asset in store.list_assets(job_id)]}

    @app.get("/api/v1/jobs/{job_id}/log", response_class=PlainTextResponse)
    async def job_log(job_id: str) -> PlainTextResponse:
        if store.get_job(job_id) is None:
            raise HTTPException(status_code=404, detail=translate("api.not_found"))
        path = worker.log_path(job_id)
        if not path.exists():
            return PlainTextResponse("")
        data = path.read_bytes()
        if len(data) > MAX_LOG_BYTES:
            data = data[-MAX_LOG_BYTES:]
        return PlainTextResponse(data.decode("utf-8", errors="replace"))

    @app.get("/api/v1/files/{asset_id}")
    async def download_asset(asset_id: str) -> FileResponse:
        asset = store.get_asset(asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail=translate("api.not_found"))
        path = Path(asset.path)
        if not path.exists():
            raise HTTPException(status_code=404, detail=translate("api.not_found"))
        return FileResponse(path)

    return app


def _model_payload(adapter: ModelAdapter, locale: str) -> dict[str, Any]:
    spec = adapter.spec()
    blocking = [item for item in adapter.environment_issues() if item.blocking]
    return {
        "key": spec.key,
        "name": translate(f"model.{spec.key}.name", locale=locale),
        "description": translate(f"model.{spec.key}.description", locale=locale),
        "modes": sorted(mode.value for mode in spec.modes),
        "platforms": sorted(platform.value for platform in spec.platforms),
        "frame_rule": spec.frame_rule,
        "min_frames": spec.min_frames,
        "max_frames": spec.max_frames,
        "dim_align": spec.dim_align,
        "max_width": spec.max_width,
        "max_height": spec.max_height,
        "mem_peak_gb": spec.mem_peak_gb,
        "est_sec_per_frame": spec.est_sec_per_frame,
        "available": not blocking,
        "issues": [render_issue(item, locale) for item in blocking],
    }
