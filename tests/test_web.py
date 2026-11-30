"""The web UI ships inside the package and must stay self-contained.

There is no build step and no CDN, so a wheel installed on a machine without
network access still serves a working page. These tests pin that promise and
keep the ``ui.*`` catalog in sync with the strings the UI actually asks for.
The UI builds some keys at runtime (``status.<value>``, ``stage.<name>``);
those are checked against the enums and the stage table instead of the source
text.
"""

from __future__ import annotations

import re
from pathlib import Path

from siliconreel.adapters.base import STAGE_RANGE
from siliconreel.i18n import SUPPORTED_LOCALES, catalog_keys
from siliconreel.models import JobStatus, Mode

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "src" / "siliconreel" / "web"

UI_KEY = re.compile(r"""['"](ui\.[a-z0-9_]+)['"]""")
EXTERNAL = re.compile(r"""(?:src|href)\s*=\s*["']https?://""", re.IGNORECASE)


def _ui_source() -> str:
    return "\n".join((WEB / name).read_text(encoding="utf-8") for name in ("index.html", "app.js"))


def test_web_assets_are_packaged() -> None:
    for name in ("index.html", "app.js", "styles.css", "vendor/alpine.min.js"):
        assert (WEB / name).is_file(), name
    # A truncated download would still be a file; Alpine is ~45 KB.
    assert (WEB / "vendor" / "alpine.min.js").stat().st_size > 20_000


def test_ui_loads_nothing_from_the_network() -> None:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert EXTERNAL.search(html) is None, "the UI must not load anything from a CDN"


def test_every_ui_key_used_exists_in_every_locale() -> None:
    used = set(UI_KEY.findall(_ui_source()))
    assert used, "the UI stopped referencing its own catalog"
    for locale in SUPPORTED_LOCALES:
        missing = sorted(used - catalog_keys(locale))
        assert missing == [], f"{locale} is missing UI keys: {missing}"


def test_no_ui_key_is_dead() -> None:
    used = set(UI_KEY.findall(_ui_source()))
    declared = {key for key in catalog_keys("en") if key.startswith("ui.")}
    assert sorted(declared - used) == [], "unused ui.* keys in en.json"


def test_runtime_keys_exist() -> None:
    known = catalog_keys("en")
    for status in JobStatus:
        assert f"status.{status.value}" in known
    for mode in Mode:
        assert f"mode.{mode.value}" in known
    for stage in STAGE_RANGE:
        assert f"stage.{stage}" in known
    for extra in ("stage.upscaling", "stage.verifying", "stage.done"):
        assert extra in known
