"""Settings defaults and environment overrides."""

from __future__ import annotations

from pathlib import Path

import pytest

from siliconreel.settings import Settings, default_data_dir


def test_subdirectories_are_derived(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    assert settings.output_path == tmp_path / "data" / "outputs"
    assert settings.work_path == tmp_path / "data" / "work"
    assert settings.database_path == tmp_path / "data" / "jobs.sqlite3"


def test_ensure_directories_creates_everything(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_directories()
    assert settings.data_dir.is_dir()
    assert settings.output_path.is_dir()
    assert settings.work_path.is_dir()


def test_explicit_paths_win(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        output_dir=tmp_path / "clips",
        work_dir=tmp_path / "tmp",
        db_path=tmp_path / "db.sqlite3",
    )
    assert settings.output_path == tmp_path / "clips"
    assert settings.work_path == tmp_path / "tmp"
    assert settings.database_path == tmp_path / "db.sqlite3"


def test_environment_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SILICONREEL_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SILICONREEL_PORT", "9999")
    monkeypatch.setenv("SILICONREEL_HOST", "0.0.0.0")
    monkeypatch.setenv("SILICONREEL_LANG", "zh-CN")

    settings = Settings.from_env()
    assert settings.data_dir == tmp_path / "data"
    assert settings.port == 9999
    assert settings.host == "0.0.0.0"
    assert settings.locale == "zh-CN"


def test_default_data_dir_is_absolute() -> None:
    assert default_data_dir().is_absolute()
