"""Move an import from `inbox/` to `accepted/` or `rejected/` after validation.

Both the data file and its manifest move together, so `accepted/` and
`rejected/` never contain an orphaned file without its manifest.
"""

from __future__ import annotations

import shutil
from pathlib import Path


def accept_import(data_file: Path, manifest_file: Path, *, accepted_dir: Path) -> tuple[Path, Path]:
    accepted_dir.mkdir(parents=True, exist_ok=True)
    return (
        Path(shutil.move(str(data_file), accepted_dir / data_file.name)),
        Path(shutil.move(str(manifest_file), accepted_dir / manifest_file.name)),
    )


def reject_import(
    data_file: Path, manifest_file: Path, *, rejected_dir: Path, reason: str
) -> tuple[Path, Path]:
    rejected_dir.mkdir(parents=True, exist_ok=True)
    moved_data = Path(shutil.move(str(data_file), rejected_dir / data_file.name))
    moved_manifest = Path(shutil.move(str(manifest_file), rejected_dir / manifest_file.name))
    (rejected_dir / f"{data_file.stem}.rejection_reason.txt").write_text(reason, encoding="utf-8")
    return moved_data, moved_manifest
