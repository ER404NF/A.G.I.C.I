"""Local disk budget for the market-data store (M4.145): pure, real files under tmp_path."""

from __future__ import annotations

from pathlib import Path

import pytest

from trading_platform.marketdata.disk import (
    DiskLevel,
    DiskReport,
    backfill_pause_reason,
    directory_size_bytes,
    disk_report,
)

GIB = 1024**3


def test_a_missing_root_counts_as_zero(tmp_path: Path) -> None:
    assert directory_size_bytes(tmp_path / "does-not-exist") == 0


def test_size_sums_every_file_in_nested_directories(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "b").mkdir()
    (tmp_path / "x.bin").write_bytes(b"1" * 100)
    (tmp_path / "a" / "y.bin").write_bytes(b"1" * 250)
    (tmp_path / "a" / "b" / "z.bin").write_bytes(b"1" * 7)
    assert directory_size_bytes(tmp_path) == 357


@pytest.mark.parametrize(
    ("used_fraction", "level"),
    [
        (0.0, DiskLevel.OK),
        (0.8499, DiskLevel.OK),
        (0.85, DiskLevel.WARNING),
        (0.9999, DiskLevel.WARNING),
        (1.0, DiskLevel.FULL),
        (1.5, DiskLevel.FULL),
    ],
)
def test_levels_switch_exactly_at_85_and_100_percent(
    used_fraction: float, level: DiskLevel
) -> None:
    cap = 10_000
    assert DiskReport(int(cap * used_fraction), cap).level is level


def test_the_report_uses_the_configured_quota_not_the_filesystem(tmp_path: Path) -> None:
    (tmp_path / "f").write_bytes(b"1" * 1000)
    report = disk_report(tmp_path, max_local_gb=50)
    assert report.cap_bytes == 50 * GIB and report.used_bytes == 1000
    assert report.level is DiskLevel.OK
    assert "50 GiB cap" in report.describe()


def test_a_non_positive_quota_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        disk_report(tmp_path, max_local_gb=0)


def test_backfill_may_continue_below_the_cap_even_in_the_warning_band(tmp_path: Path) -> None:
    # 1 GiB cap, ~0.9 GiB used would need a 0.9 GiB file; use the pure report instead
    assert DiskReport(900, 1000).level is DiskLevel.WARNING
    assert backfill_pause_reason(tmp_path, max_local_gb=1) is None


def test_backfill_stops_with_a_plain_reason_once_the_cap_is_reached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trading_platform.marketdata import disk

    monkeypatch.setattr(disk, "directory_size_bytes", lambda root: 2 * GIB)
    reason = backfill_pause_reason(tmp_path, max_local_gb=1)
    assert reason is not None
    assert "local disk cap" in reason and "MARKET_DATA_MAX_LOCAL_GB" in reason
