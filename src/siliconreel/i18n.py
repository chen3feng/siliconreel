"""Minimal, dependency-free message catalog.

Design notes:

* Catalogs are flat JSON objects keyed by dotted strings (``issue.low_disk``).
* ``en`` is the source of truth. A missing key in another locale falls back to
  English, never to the raw key, so the UI degrades to a readable sentence.
* Locale detection follows the OS: ``SILICONREEL_LANG`` first, then the usual
  POSIX ``LC_ALL`` / ``LC_MESSAGES`` / ``LANG`` chain. Only ``en`` and
  ``zh-CN`` are shipped today; adding a locale is one JSON file plus one entry
  in :data:`SUPPORTED_LOCALES`.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from functools import cache
from importlib import resources
from typing import Any

DEFAULT_LOCALE = "en"
SUPPORTED_LOCALES: tuple[str, ...] = ("en", "zh-CN")

#: Environment variables consulted, in order, when no locale is requested.
LOCALE_ENV_VARS: tuple[str, ...] = ("SILICONREEL_LANG", "LC_ALL", "LC_MESSAGES", "LANG")


def normalize_locale(value: str | None) -> str | None:
    """Map a POSIX or BCP-47 locale tag onto a shipped locale.

    ``zh_CN.UTF-8``, ``zh-Hans-CN`` and ``zh`` all resolve to ``zh-CN``;
    ``en_US.UTF-8`` and ``C`` resolve to ``en``. Unknown languages return
    ``None`` so the caller can keep looking.
    """
    if not value:
        return None
    tag = value.strip().lower().replace("_", "-").split(".", 1)[0]
    if tag.startswith("zh"):
        return "zh-CN"
    if tag in {"c", "posix"} or tag.startswith("en"):
        return "en"
    return None


def detect_locale(
    explicit: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Pick the UI locale: explicit choice, then OS settings, then English."""
    env = os.environ if environ is None else environ
    candidates = [explicit, *(env.get(name) for name in LOCALE_ENV_VARS)]
    for candidate in candidates:
        locale = normalize_locale(candidate)
        if locale is not None:
            return locale
    return DEFAULT_LOCALE


@cache
def catalog(locale: str) -> dict[str, str]:
    """Load and cache one locale catalog.

    Raises :class:`FileNotFoundError` for a locale that is not shipped; callers
    that accept user input should run it through :func:`normalize_locale` first.
    """
    resource = resources.files("siliconreel").joinpath("locales", f"{locale}.json")
    with resource.open(encoding="utf-8") as handle:
        data: Any = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"locale catalog {locale!r} must be a JSON object")
    return {str(key): str(value) for key, value in data.items()}


def translate(key: str, *, locale: str | None = None, **params: object) -> str:
    """Render ``key`` in ``locale`` (auto-detected when omitted).

    Unknown keys return the key itself: a visible ``issue.low_disk`` in the UI
    is a bug report, whereas an empty string hides the problem. Formatting
    errors also fall back to the unformatted template.
    """
    resolved = detect_locale(locale)
    template = catalog(resolved).get(key)
    if template is None:
        template = catalog(DEFAULT_LOCALE).get(key, key)
    try:
        return template.format(**params)
    except (KeyError, IndexError, ValueError):
        return template


def catalog_keys(locale: str) -> frozenset[str]:
    """All keys defined for ``locale``; used by the docs/consistency test."""
    return frozenset(catalog(locale))
