"""Documentation stays consistent with the code and across languages.

These tests are cheap and catch the two failures that actually happen: a
translated catalog drifting from English, and a message key used in code that
nobody added to the catalog.
"""

from __future__ import annotations

import re
from pathlib import Path

from siliconreel import __version__
from siliconreel.i18n import SUPPORTED_LOCALES, catalog, catalog_keys

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "siliconreel"
DOCS = ROOT / "docs"

PLACEHOLDER = re.compile(r"\{(\w+)\}")
LITERAL_KEY = re.compile(r'"(?:app|status|mode|model|stage|issue|error|api|cli)\.[a-z0-9_.-]+"')

DOC_PAIRS = ("backends", "architecture", "configuration", "h3-windows-comfy", "platforms")


def test_readme_is_the_english_entry_point() -> None:
    english = ROOT / "README.md"
    chinese = ROOT / "README.zh-CN.md"
    assert english.exists() and chinese.exists()
    assert "README.zh-CN.md" in english.read_text(encoding="utf-8")
    assert "README.md" in chinese.read_text(encoding="utf-8")


def test_docs_are_bilingual() -> None:
    for name in DOC_PAIRS:
        english = DOCS / f"{name}.md"
        chinese = DOCS / f"{name}.zh-CN.md"
        assert english.exists(), english
        assert chinese.exists(), chinese
        assert len(english.read_text(encoding="utf-8").splitlines()) > 20
        assert len(chinese.read_text(encoding="utf-8").splitlines()) > 20
        assert f"{name}.zh-CN.md" in english.read_text(encoding="utf-8")
        assert f"{name}.md" in chinese.read_text(encoding="utf-8")


def test_placeholders_match_across_locales() -> None:
    english = catalog("en")
    for locale in SUPPORTED_LOCALES:
        translated = catalog(locale)
        for key in catalog_keys("en"):
            assert PLACEHOLDER.findall(english[key]) == PLACEHOLDER.findall(translated[key]), (
                f"placeholder drift in {locale}:{key}"
            )


def test_every_literal_message_key_exists() -> None:
    known = catalog_keys("en")
    used: set[str] = set()
    for path in SOURCE.rglob("*.py"):
        used.update(LITERAL_KEY.findall(path.read_text(encoding="utf-8")))
    # Strip the quotes captured by the pattern.
    used = {key.strip('"') for key in used}
    missing = sorted(used - known)
    assert missing == [], f"message keys missing from en.json: {missing}"


def test_pyproject_declares_mit_and_entry_point() -> None:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'license = { text = "MIT" }' in text
    assert 'siliconreel = "siliconreel.__main__:main"' in text
    assert f'version = "{__version__}"' in text, "pyproject and __init__ versions drifted"


def test_license_file_is_mit() -> None:
    text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert text.startswith("MIT License")
    assert "CHEN Feng" in text
