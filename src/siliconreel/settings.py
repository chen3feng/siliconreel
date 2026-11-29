"""Runtime settings and platform-appropriate default directories.

Everything is overridable through environment variables so the same code runs
from a checkout, from a packaged app, and (later) from a Windows install. See
``docs/configuration.md`` for the full table.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from siliconreel.adapters.base import env_int, env_path, env_str
from siliconreel.host import Platform, current_platform

APP_DIR_NAME = "SiliconReel"


def default_data_dir() -> Path:
    """Per-user data directory following each OS's convention."""
    platform = current_platform()
    if platform is Platform.MACOS:
        return Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    if platform is Platform.WINDOWS:
        local = os.environ.get("LOCALAPPDATA")
        base = Path(local) if local else Path.home() / "AppData" / "Local"
        return base / APP_DIR_NAME
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "siliconreel"


@dataclass(slots=True)
class Settings:
    """Paths and network binding for one SiliconReel instance."""

    data_dir: Path = field(default_factory=default_data_dir)
    output_dir: Path | None = None
    work_dir: Path | None = None
    db_path: Path | None = None
    host: str = "127.0.0.1"
    port: int = 8765
    locale: str | None = None

    def __post_init__(self) -> None:
        self.data_dir = self.data_dir.expanduser()
        self.output_dir = (self.output_dir or self.data_dir / "outputs").expanduser()
        self.work_dir = (self.work_dir or self.data_dir / "work").expanduser()
        self.db_path = (self.db_path or self.data_dir / "jobs.sqlite3").expanduser()

    @classmethod
    def from_env(cls) -> Settings:
        data_dir = env_path("SILICONREEL_DATA_DIR", default_data_dir())
        return cls(
            data_dir=data_dir,
            output_dir=env_path("SILICONREEL_OUTPUT_DIR", data_dir / "outputs"),
            work_dir=env_path("SILICONREEL_WORK_DIR", data_dir / "work"),
            db_path=env_path("SILICONREEL_DB", data_dir / "jobs.sqlite3"),
            host=env_str("SILICONREEL_HOST", "127.0.0.1"),
            port=env_int("SILICONREEL_PORT", 8765),
            locale=env_str("SILICONREEL_LANG", "") or None,
        )

    @property
    def output_path(self) -> Path:
        assert self.output_dir is not None
        return self.output_dir

    @property
    def work_path(self) -> Path:
        assert self.work_dir is not None
        return self.work_dir

    @property
    def database_path(self) -> Path:
        assert self.db_path is not None
        return self.db_path

    def ensure_directories(self) -> None:
        """Create the data, output and work directories."""
        for directory in (self.data_dir, self.output_path, self.work_path):
            directory.mkdir(parents=True, exist_ok=True)
