"""HTTP surface: CRUD, locale negotiation, error paths."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from siliconreel.api import create_app
from siliconreel.db import Store
from siliconreel.models import Asset, GenerationRequest, JobStatus, Mode, make_issue
from siliconreel.preflight import Environment, Preflight
from siliconreel.settings import Settings
from siliconreel.worker import Worker, WorkerConfig

from .conftest import FakeAdapter


@pytest.fixture
def client(store: Store, tmp_path: Path, healthy_env: Environment) -> Iterator[TestClient]:
    with _build_client(store, tmp_path, healthy_env, FakeAdapter()) as test_client:
        yield test_client


def _build_client(
    store: Store, tmp_path: Path, env: Environment, adapter: FakeAdapter
) -> TestClient:
    adapters = {adapter.spec().key: adapter}
    preflight = Preflight(adapters, disk_root=tmp_path, env_probe=lambda _root: env)
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_directories()
    worker = Worker(
        store,
        adapters,
        preflight,
        output_dir=settings.output_path,
        work_dir=settings.work_path,
        config=WorkerConfig(keep_awake=False),
    )
    app = create_app(
        store=store,
        worker=worker,
        adapters=adapters,
        preflight=preflight,
        settings=settings,
        start_worker=False,
    )
    return TestClient(app)


def test_health(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_root_serves_the_ui(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    body = response.text
    assert "<title>SiliconReel</title>" in body
    assert "/static/app.js" in body
    assert "/static/vendor/alpine.min.js" in body


def test_static_assets_are_served(client: TestClient) -> None:
    for path in ("/static/app.js", "/static/styles.css", "/static/vendor/alpine.min.js"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.content, path


def test_api_docs_stay_available(client: TestClient) -> None:
    response = client.get("/docs")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]


def test_models_listing(client: TestClient) -> None:
    payload = client.get("/api/v1/models").json()
    assert [model["key"] for model in payload["models"]] == ["fake"]
    model = payload["models"][0]
    assert model["available"] is True
    assert model["frame_rule"] == "1n+0"


def test_locales(client: TestClient) -> None:
    payload = client.get("/api/v1/locales").json()
    assert "en" in payload["supported"]
    assert "zh-CN" in payload["supported"]

    catalog = client.get("/api/v1/locales/zh-CN").json()
    assert catalog["app.name"] == "SiliconReel"
    assert client.get("/api/v1/locales/fr").status_code == 404


def test_system_reports_host_and_counts(client: TestClient) -> None:
    payload = client.get("/api/v1/system").json()
    assert payload["host"]["platform"]
    assert payload["counts"] == {}


def test_create_get_and_list_jobs(client: TestClient) -> None:
    created = client.post(
        "/api/v1/jobs",
        json={"model": "fake", "mode": "t2v", "prompt": "a fox"},
    )
    assert created.status_code == 202
    job = created.json()
    assert job["status"] == "queued"
    assert job["status_label"] == "Queued"

    fetched = client.get(f"/api/v1/jobs/{job['id']}").json()
    assert fetched["request"]["prompt"] == "a fox"

    listing = client.get("/api/v1/jobs").json()
    assert [item["id"] for item in listing["jobs"]] == [job["id"]]
    assert listing["counts"] == {"queued": 1}


def test_language_negotiation(client: TestClient) -> None:
    job = client.post("/api/v1/jobs", json={"model": "fake", "prompt": "x"}).json()
    chinese = client.get(f"/api/v1/jobs/{job['id']}", params={"lang": "zh-CN"}).json()
    assert chinese["status_label"] == "排队中"

    header = client.get(
        f"/api/v1/jobs/{job['id']}", headers={"accept-language": "zh-CN,zh;q=0.9"}
    ).json()
    assert header["status_label"] == "排队中"


def test_preflight_endpoint_reports_blocking_issues(client: TestClient) -> None:
    ok = client.post("/api/v1/preflight", json={"model": "fake", "prompt": "x", "steps": 16}).json()
    assert ok["ok"] is True

    bad = client.post(
        "/api/v1/preflight",
        json={"model": "fake", "prompt": "x", "steps": 0},
        params={"lang": "zh-CN"},
    ).json()
    assert bad["ok"] is False
    assert bad["issues"][0]["code"] == "steps_range"
    assert "步数" in bad["issues"][0]["message"]


def test_cancel_and_retry(client: TestClient) -> None:
    job = client.post("/api/v1/jobs", json={"model": "fake", "prompt": "x"}).json()

    cancelled = client.post(f"/api/v1/jobs/{job['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "failed"
    assert cancelled.json()["error_key"] == "error.cancelled"

    again = client.post(f"/api/v1/jobs/{job['id']}/cancel")
    assert again.status_code == 409

    retried = client.post(f"/api/v1/jobs/{job['id']}/retry")
    assert retried.status_code == 200
    assert retried.json()["status"] == "queued"
    assert retried.json()["error_key"] is None


def test_assets_and_log_for_a_new_job(client: TestClient) -> None:
    job = client.post("/api/v1/jobs", json={"model": "fake", "prompt": "x"}).json()
    assert client.get(f"/api/v1/jobs/{job['id']}/assets").json() == {"assets": []}
    log = client.get(f"/api/v1/jobs/{job['id']}/log")
    assert log.status_code == 200
    assert log.text == ""


def test_missing_resources_return_404(client: TestClient) -> None:
    assert client.get("/api/v1/jobs/nope").status_code == 404
    assert client.get("/api/v1/jobs/nope/assets").status_code == 404
    assert client.get("/api/v1/jobs/nope/log").status_code == 404
    assert client.get("/api/v1/files/nope").status_code == 404
    assert client.post("/api/v1/jobs/nope/cancel").status_code == 404


def test_invalid_body_is_rejected(client: TestClient) -> None:
    response = client.post("/api/v1/jobs", json={"prompt": "x"})
    assert response.status_code == 422


def test_download_asset(client: TestClient, store: Store, tmp_path: Path) -> None:
    job = store.create_job(GenerationRequest(model="fake", mode=Mode.T2V, prompt="x"))
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video-bytes")
    asset = Asset(
        id="asset1",
        job_id=job.id,
        kind="video",
        path=str(clip),
        width=832,
        height=480,
        frames=56,
        duration_s=2.3,
        size_bytes=clip.stat().st_size,
        created_at=0.0,
    )
    store.add_asset(asset)

    response = client.get("/api/v1/files/asset1")
    assert response.status_code == 200
    assert response.content == b"video-bytes"
    assert client.get(f"/api/v1/jobs/{job.id}/assets").json()["assets"][0]["id"] == "asset1"

    clip.unlink()
    assert client.get("/api/v1/files/asset1").status_code == 404


def test_system_reports_the_active_job(client: TestClient, store: Store) -> None:
    job = store.create_job(GenerationRequest(model="fake", mode=Mode.T2V, prompt="x"))
    store.set_status(job.id, JobStatus.RUNNING)
    payload = client.get("/api/v1/system").json()
    assert payload["active_job"]["id"] == job.id
    assert payload["counts"] == {"running": 1}


def test_models_report_blocking_environment_issues(
    store: Store, tmp_path: Path, healthy_env: Environment
) -> None:
    missing = make_issue(
        "missing_binary", "issue.missing_binary", binary="vpipe", env="SILICONREEL_VPIPE"
    )
    with _build_client(
        store, tmp_path, healthy_env, FakeAdapter(issues=[missing])
    ) as blocking_client:
        payload = blocking_client.get("/api/v1/models", params={"lang": "zh-CN"}).json()
    model = payload["models"][0]
    assert model["available"] is False
    assert model["issues"][0]["code"] == "missing_binary"
    assert "vpipe" in model["issues"][0]["message"]
