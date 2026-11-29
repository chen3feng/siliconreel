"""SiliconReel — a local video-generation studio for Apple Silicon.

The package is organised in three layers:

* :mod:`siliconreel.models` — platform-neutral domain types.
* :mod:`siliconreel.adapters` — one adapter per generation backend.
* :mod:`siliconreel.worker` / :mod:`siliconreel.api` — orchestration and HTTP.

Backends are macOS-only today (vpipe and MLX). The orchestration layer does not
assume that: adapters declare the platforms they run on, and
:mod:`siliconreel.host` isolates the few genuinely OS-specific operations.
"""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["__version__"]
