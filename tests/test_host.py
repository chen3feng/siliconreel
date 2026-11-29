"""Host abstraction: platform detection, disk probe, sleep prevention."""

from __future__ import annotations

from pathlib import Path

from siliconreel.host import (
    Platform,
    PowerKeeper,
    current_platform,
    describe_host,
    free_disk_gb,
    resolve_executable,
    subprocess_creation_flags,
)


def test_current_platform_is_known() -> None:
    assert current_platform() in set(Platform)


def test_free_disk_gb_reads_the_volume(tmp_path: Path) -> None:
    assert free_disk_gb(tmp_path) > 0
    assert free_disk_gb(tmp_path / "does" / "not" / "exist" / "yet") > 0


def test_resolve_executable() -> None:
    assert resolve_executable("definitely-not-a-real-binary-xyz") is None


def test_creation_flags_are_zero_off_windows() -> None:
    flags = subprocess_creation_flags()
    if current_platform() is Platform.WINDOWS:
        assert flags >= 0
    else:
        assert flags == 0


def test_disabled_power_keeper_is_a_noop() -> None:
    with PowerKeeper(enabled=False) as keeper:
        assert keeper is not None


def test_describe_host_shape() -> None:
    info = describe_host()
    assert info["platform"] in {platform.value for platform in Platform}
    assert isinstance(info["python"], str)
    assert "total_memory_gb" in info
    assert "free_disk_gb" in info
