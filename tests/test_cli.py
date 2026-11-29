"""CLI entry points. ``serve`` is tested with uvicorn patched out."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from siliconreel import __version__
from siliconreel.__main__ import main
from siliconreel.db import Store


def test_version_exits(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["--version"])
    assert raised.value.code == 0
    assert f"siliconreel {__version__}" in capsys.readouterr().out


def test_system_prints_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["system"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["platform"]


def test_submit_creates_a_queued_job(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        [
            "submit",
            "--model",
            "h3",
            "--prompt",
            "a red fox",
            "--data-dir",
            str(tmp_path),
            "--no-preflight",
            "--lang",
            "en",
        ]
    )
    assert code == 0
    job_id = capsys.readouterr().out.strip()
    assert len(job_id) == 32

    with Store(tmp_path / "jobs.sqlite3") as store:
        job = store.get_job(job_id)
    assert job is not None
    assert job.request.prompt == "a red fox"
    assert job.request.model == "h3"


def test_submit_preflight_failure_exits_nonzero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(
        [
            "submit",
            "--model",
            "h3",
            "--prompt",
            "",
            "--data-dir",
            str(tmp_path),
            "--lang",
            "en",
        ]
    )
    assert code == 1
    assert "empty_prompt" in capsys.readouterr().err


def test_drain_empty_queue(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["drain", "--data-dir", str(tmp_path), "--lang", "en"]) == 0
    assert "Queue drained" in capsys.readouterr().out


def test_serve_calls_uvicorn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    captured: dict[str, object] = {}

    def fake_run(app: object, **kwargs: object) -> None:
        captured["app"] = app
        captured.update(kwargs)

    monkeypatch.setattr("siliconreel.__main__.uvicorn.run", fake_run)
    code = main(
        [
            "serve",
            "--data-dir",
            str(tmp_path),
            "--no-worker",
            "--lang",
            "en",
            "--host",
            "127.0.0.1",
            "--port",
            "9999",
        ]
    )
    assert code == 0
    assert captured["port"] == 9999
    assert captured["host"] == "127.0.0.1"
    assert "Serving on http://127.0.0.1:9999" in capsys.readouterr().out


def test_bare_invocation_defaults_to_serve(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    called: list[object] = []
    monkeypatch.setattr("siliconreel.__main__.uvicorn.run", lambda app, **kw: called.append(app))
    monkeypatch.setenv("SILICONREEL_DATA_DIR", str(tmp_path))

    assert main([]) == 0
    assert called
    assert "Serving on" in capsys.readouterr().out
