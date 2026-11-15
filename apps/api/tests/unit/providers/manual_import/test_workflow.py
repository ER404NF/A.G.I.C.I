from pathlib import Path

from trading_platform.data_sources.providers.manual_import.workflow import (
    accept_import,
    reject_import,
)


def _make_inbox_pair(tmp_path: Path) -> tuple[Path, Path]:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    data_file = inbox / "bist_daily_bars.csv"
    manifest_file = inbox / "bist_daily_bars.manifest.yaml"
    data_file.write_text("date,open,high,low,close,volume\n", encoding="utf-8")
    manifest_file.write_text("provider: manual_csv\n", encoding="utf-8")
    return data_file, manifest_file


def test_accept_import_moves_both_files_together(tmp_path: Path) -> None:
    data_file, manifest_file = _make_inbox_pair(tmp_path)
    accepted_dir = tmp_path / "accepted"

    moved_data, moved_manifest = accept_import(data_file, manifest_file, accepted_dir=accepted_dir)

    assert moved_data.parent == accepted_dir
    assert moved_manifest.parent == accepted_dir
    assert not data_file.exists()
    assert not manifest_file.exists()
    assert moved_data.exists()
    assert moved_manifest.exists()


def test_reject_import_moves_files_and_writes_a_reason(tmp_path: Path) -> None:
    data_file, manifest_file = _make_inbox_pair(tmp_path)
    rejected_dir = tmp_path / "rejected"

    moved_data, _ = reject_import(
        data_file, manifest_file, rejected_dir=rejected_dir, reason="schema mismatch"
    )

    assert moved_data.parent == rejected_dir
    reason_file = rejected_dir / "bist_daily_bars.rejection_reason.txt"
    assert reason_file.read_text(encoding="utf-8") == "schema mismatch"
