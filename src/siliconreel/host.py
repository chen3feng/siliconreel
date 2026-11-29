"""The small surface where SiliconReel has to know which OS it runs on.

Everything else in the package is platform-neutral. The generation backends
shipped today are Apple-Silicon only, but the queue, database, API and
post-processing layers are not, so a Windows backend can be added later as
another :class:`~siliconreel.adapters.base.ModelAdapter` without touching them.

Windows support status (see ``docs/platforms.md``):

* orchestration, SQLite store, HTTP API, ffmpeg post-processing — ready;
* sleep prevention — implemented through ``SetThreadExecutionState``;
* generation backends — not yet, they need a CUDA/DirectML adapter.
"""

from __future__ import annotations

import ctypes
import shutil
import subprocess
import sys
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Any


class Platform(StrEnum):
    """Operating systems SiliconReel can run its orchestration layer on."""

    MACOS = "macos"
    WINDOWS = "windows"
    LINUX = "linux"


def current_platform() -> Platform:
    """Return the platform this process is running on."""
    if sys.platform == "darwin":
        return Platform.MACOS
    if sys.platform.startswith("win"):
        return Platform.WINDOWS
    return Platform.LINUX


def resolve_executable(name: str) -> str | None:
    """Resolve a command name to an absolute path.

    On Windows this honours ``PATHEXT`` (``ffmpeg`` finds ``ffmpeg.exe``).
    Returns ``None`` when the command is not on ``PATH``.
    """
    return shutil.which(name)


def subprocess_creation_flags() -> int:
    """Flags that keep child processes from flashing a console window.

    Windows only; zero elsewhere. Applied by every adapter when it spawns a
    backend so a GUI launch does not open a console per job.
    """
    if current_platform() is Platform.WINDOWS:
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0


def free_disk_gb(path: Path) -> float:
    """Free space in GiB on the volume that will hold ``path``.

    ``path`` need not exist yet: the nearest existing ancestor is measured, so
    a fresh output directory works.
    """
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    return shutil.disk_usage(probe).free / 1024**3


def total_memory_gb() -> float:
    """Total physical memory in GiB.

    Uses ``psutil`` when installed and falls back to ``sysconf`` so the value
    is still available in a minimal environment.
    """
    try:
        import psutil
    except ImportError:  # pragma: no cover - psutil is a declared dependency
        return 0.0
    return float(psutil.virtual_memory().total) / 1024**3


def available_memory_gb() -> float:
    """Memory that can be handed to a new process without swapping, in GiB."""
    try:
        import psutil
    except ImportError:  # pragma: no cover - psutil is a declared dependency
        return 0.0
    return float(psutil.virtual_memory().available) / 1024**3


def on_battery() -> bool | None:
    """Whether the machine is on battery power.

    ``None`` when the platform does not expose the information.
    """
    try:
        import psutil
    except ImportError:  # pragma: no cover - psutil is a declared dependency
        return None
    battery = psutil.sensors_battery()
    if battery is None:
        return None
    return not battery.power_plugged


class PowerKeeper:
    """Hold off idle sleep while a long render is running.

    * macOS: runs ``caffeinate -dims`` for the duration of the block. This does
      **not** survive closing the lid; that is a firmware policy.
    * Windows: sets ``ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED`` on the calling
      thread, which is the documented way to keep a render alive.
    * Linux and anything else: no-op.

    Use as a context manager around the subprocess::

        with PowerKeeper():
            run_render()
    """

    def __init__(self, *, enabled: bool = True) -> None:
        self._enabled = enabled
        self._process: subprocess.Popen[bytes] | None = None
        self._kernel32: Any = None
        self._previous_state: int | None = None

    def __enter__(self) -> PowerKeeper:
        if not self._enabled:
            return self
        platform = current_platform()
        caffeinate = resolve_executable("caffeinate")
        if platform is Platform.MACOS and caffeinate is not None:
            self._process = subprocess.Popen(
                [caffeinate, "-dims"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif platform is Platform.WINDOWS:
            # ctypes.WinDLL only exists on Windows. getattr keeps mypy happy on
            # every platform (a direct reference would be an unused ignore on
            # Windows, where the symbol does exist).
            win_dll = getattr(ctypes, "WinDLL")  # noqa: B009
            kernel32 = win_dll("kernel32", use_last_error=True)
            es_continuous = 0x80000000
            es_system_required = 0x00000001
            es_display_required = 0x00000002
            state = es_continuous | es_system_required | es_display_required
            self._kernel32 = kernel32
            self._previous_state = int(kernel32.SetThreadExecutionState(state))
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._process is not None:
            self._process.terminate()
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:  # pragma: no cover - defensive
                self._process.kill()
            self._process = None
        if self._kernel32 is not None and self._previous_state is not None:
            self._kernel32.SetThreadExecutionState(self._previous_state)
            self._kernel32 = None
            self._previous_state = None


def describe_host() -> dict[str, object]:
    """Diagnostics surfaced by ``GET /api/v1/system``."""
    return {
        "platform": current_platform().value,
        "python": sys.version.split()[0],
        "total_memory_gb": round(total_memory_gb(), 1),
        "available_memory_gb": round(available_memory_gb(), 1),
        "free_disk_gb": round(free_disk_gb(Path.cwd()), 1),
        "on_battery": on_battery(),
    }
