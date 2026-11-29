"""Locale detection, catalog consistency and message rendering."""

from __future__ import annotations

import pytest

from siliconreel.i18n import (
    DEFAULT_LOCALE,
    SUPPORTED_LOCALES,
    catalog,
    catalog_keys,
    detect_locale,
    normalize_locale,
    translate,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("en", "en"),
        ("en_US.UTF-8", "en"),
        ("C", "en"),
        ("POSIX", "en"),
        ("zh", "zh-CN"),
        ("zh_CN.UTF-8", "zh-CN"),
        ("zh-Hans-CN", "zh-CN"),
        ("fr_FR", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_locale(value: str | None, expected: str | None) -> None:
    assert normalize_locale(value) == expected


def test_detect_locale_prefers_explicit() -> None:
    assert detect_locale("zh-CN", {"LANG": "en_US.UTF-8"}) == "zh-CN"


def test_detect_locale_uses_environment_chain() -> None:
    assert detect_locale(None, {"LC_ALL": "zh_CN.UTF-8", "LANG": "en_US"}) == "zh-CN"
    assert detect_locale(None, {"LANG": "en_GB.UTF-8"}) == "en"


def test_detect_locale_falls_back_to_english() -> None:
    assert detect_locale(None, {}) == DEFAULT_LOCALE


def test_every_shipped_locale_has_the_same_keys() -> None:
    reference = catalog_keys(DEFAULT_LOCALE)
    for locale in SUPPORTED_LOCALES:
        assert catalog_keys(locale) == reference, f"{locale} key set drifted"


def test_translate_renders_parameters() -> None:
    text = translate("issue.low_disk", locale="en", free_gb=1.5, required_gb=8, model="H3")
    assert "1.5" in text and "8" in text and "H3" in text
    chinese = translate("issue.low_disk", locale="zh-CN", free_gb=1.5, required_gb=8, model="H3")
    assert "1.5" in chinese and "8" in chinese


def test_unsupported_locale_degrades_to_english() -> None:
    # An unshipped locale must not crash the API; detection falls back to en.
    assert translate("app.name", locale="fr") == catalog("en")["app.name"]
    with pytest.raises(FileNotFoundError):
        catalog("fr")


def test_unknown_key_is_returned_verbatim() -> None:
    assert translate("does.not.exist", locale="en") == "does.not.exist"


def test_formatting_error_returns_the_template() -> None:
    text = translate("issue.low_disk", locale="en")  # missing parameters
    assert "{free_gb}" in text
