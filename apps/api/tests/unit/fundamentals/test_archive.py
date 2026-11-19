"""Reading SEC bulk ZIPs safely (M8.93; security tests M8.106 #104 ZIP bomb, #105 oversized
artifact, #106 unsafe filename traversal)."""

from __future__ import annotations

import os
import zipfile
from pathlib import Path

import pytest

from trading_platform.fundamentals.ingestion.archive import (
    ArchiveLimits,
    ArchiveRejected,
    BulkArchive,
    RejectionReason,
)

MAIN = "CIK0000789019.json"
SHARD_1 = "CIK0000789019-submissions-001.json"
SHARD_2 = "CIK0000789019-submissions-002.json"


def make_zip(path: Path, members: dict[str, bytes], *, method: int = zipfile.ZIP_DEFLATED) -> Path:
    with zipfile.ZipFile(path, "w", compression=method) as archive:
        for name, data in members.items():
            archive.writestr(zipfile.ZipInfo(name), data, compress_type=method)
    return path


def tight(**over: int) -> ArchiveLimits:
    base = {"max_member_bytes": 10_000, "max_total_bytes": 1_000_000, "max_ratio": 20}
    return ArchiveLimits(**{"ratio_floor_bytes": 1_000, **base, **over})


def test_it_lists_the_issuers_and_their_files_in_published_order(tmp_path: Path) -> None:
    path = make_zip(
        tmp_path / "submissions.zip",
        {
            SHARD_2: b"{}",
            MAIN: b"{}",
            SHARD_1: b"{}",
            "CIK0000320193.json": b"{}",
            "README.txt": b"hello",
        },
    )
    with BulkArchive(path) as archive:
        assert archive.ciks() == ["0000320193", "0000789019"]
        assert archive.main_member("0000789019") == MAIN
        assert archive.shard_members("0000789019") == [SHARD_1, SHARD_2]
        assert archive.shard_members("0000320193") == []
        assert archive.ignored == 1  # README.txt is not an SEC file: left alone, never opened
        assert archive.rejections == []
        assert archive.read(MAIN) == b"{}"


# -- M8.106 #106: names that try to be paths -------------------------------------------------
@pytest.mark.parametrize(
    "name",
    [
        "../CIK0000789019.json",
        "..\\CIK0000789019.json",
        "/etc/passwd",
        "C:\\Windows\\CIK0000789019.json",
        "sub/CIK0000789019.json",
        "CIK0000789019.json/../../evil.json",
    ],
)
def test_a_name_that_is_a_path_is_never_a_member(tmp_path: Path, name: str) -> None:
    # zipfile turns os.sep into "/" on Windows only; on Linux a backslash stays in the member name
    member = name.replace("\\", "/") if os.sep == "\\" else name
    path = make_zip(tmp_path / "x.zip", {name: b"{}", MAIN: b"{}"})
    with BulkArchive(path) as archive:
        assert archive.ciks() == ["0000789019"]  # only the genuine file is indexed
        assert [(m, r) for m, r, _ in archive.rejections] == [(member, RejectionReason.UNSAFE_NAME)]
        with pytest.raises(ArchiveRejected) as raised:
            archive.read(member)
        assert raised.value.reason is RejectionReason.NOT_FOUND
        assert archive.read(MAIN) == b"{}"
    assert not (tmp_path.parent / "evil.json").exists()  # nothing was extracted anywhere


def test_a_name_listed_twice_is_refused_rather_than_resolved(tmp_path: Path) -> None:
    path = tmp_path / "dup.zip"
    with pytest.warns(UserWarning, match="Duplicate name"):
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(MAIN, b'{"v": 1}')
            archive.writestr(MAIN, b'{"v": 2}')  # which copy would a reader trust?
    with BulkArchive(path) as opened:
        assert opened.main_member("0000789019") is None
        assert [r for _, r, _ in opened.rejections] == [RejectionReason.DUPLICATE_NAME]
        with pytest.raises(ArchiveRejected):
            opened.read(MAIN)


# -- M8.106 #105: oversized artifact ---------------------------------------------------------
def test_a_member_over_the_cap_is_refused_before_it_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = make_zip(tmp_path / "big.zip", {MAIN: os.urandom(20_000)})  # does not compress
    with BulkArchive(path, tight()) as archive:

        def must_not_open(*args: object, **kwargs: object) -> None:
            raise AssertionError("an over-cap member was opened for reading")

        monkeypatch.setattr(zipfile.ZipFile, "open", must_not_open)
        with pytest.raises(ArchiveRejected) as raised:
            archive.read(MAIN)
        monkeypatch.undo()
        assert raised.value.reason is RejectionReason.TOO_LARGE
        assert archive.bytes_read == 0
    with BulkArchive(path, tight(max_member_bytes=50_000)) as archive:
        assert len(archive.read(MAIN)) == 20_000  # the cap is configurable, not hard-wired


def test_the_default_per_artifact_cap_is_the_specs_100_mb() -> None:
    assert ArchiveLimits().max_member_bytes == 100 * 1024 * 1024


# -- M8.106 #104: ZIP bomb -------------------------------------------------------------------
def test_a_zip_bomb_is_refused_by_its_expansion_ratio(tmp_path: Path) -> None:
    bomb = b"\x00" * 900_000  # compresses to about a kilobyte
    path = make_zip(tmp_path / "bomb.zip", {MAIN: bomb})
    with zipfile.ZipFile(path) as inspect:
        info = inspect.getinfo(MAIN)
        assert info.file_size > 100 * info.compress_size  # it really is a bomb shape
    limits = tight(max_member_bytes=10_000_000, max_ratio=20)
    with BulkArchive(path, limits) as archive:
        with pytest.raises(ArchiveRejected) as raised:
            archive.read(MAIN)
        assert raised.value.reason is RejectionReason.EXPANSION_RATIO
        assert archive.bytes_read == 0  # nothing was inflated
    # the same file passes when the guard is relaxed, so it is the guard doing the refusing
    with BulkArchive(path, tight(max_member_bytes=10_000_000, max_ratio=100_000)) as archive:
        assert archive.read(MAIN) == bomb


def test_small_members_are_not_judged_by_ratio(tmp_path: Path) -> None:
    # tiny files compress wildly in relative terms and mean nothing: below the floor, no ratio check
    path = make_zip(tmp_path / "small.zip", {MAIN: b"\x00" * 900})
    with BulkArchive(path, tight()) as archive:
        assert archive.read(MAIN) == b"\x00" * 900


def test_the_run_cannot_read_more_than_its_total_cap(tmp_path: Path) -> None:
    members = {
        MAIN: os.urandom(600),
        SHARD_1: os.urandom(600),
        SHARD_2: os.urandom(600),
    }
    path = make_zip(tmp_path / "many.zip", members)
    with BulkArchive(path, tight(max_total_bytes=1_500)) as archive:
        assert len(archive.read(MAIN)) == 600
        assert len(archive.read(SHARD_1)) == 600
        with pytest.raises(ArchiveRejected) as raised:
            archive.read(SHARD_2)
        assert raised.value.reason is RejectionReason.TOTAL_CAP
        assert archive.bytes_read == 1_200


# -- damaged and unusable archives -----------------------------------------------------------
def test_something_that_is_not_a_zip_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "fake.zip"
    path.write_bytes(b"this is not a zip file at all")
    with pytest.raises(ArchiveRejected) as raised:
        BulkArchive(path)
    assert raised.value.reason is RejectionReason.NOT_A_ZIP
    with pytest.raises(ArchiveRejected):
        BulkArchive(tmp_path / "missing.zip")


def test_a_corrupted_member_is_reported_not_returned(tmp_path: Path) -> None:
    content = b'{"cik": 789019, "marker": "abcdefghijklmnopqrstuvwxyz"}'
    path = make_zip(tmp_path / "bad.zip", {MAIN: content}, method=zipfile.ZIP_STORED)
    raw = bytearray(path.read_bytes())
    at = raw.index(b"abcdefghijklmnopqrstuvwxyz")
    raw[at] ^= 0xFF  # flip a bit of the stored data; the CRC no longer matches
    path.write_bytes(bytes(raw))
    with BulkArchive(path) as archive:
        with pytest.raises(ArchiveRejected) as raised:
            archive.read(MAIN)
        assert raised.value.reason is RejectionReason.CORRUPT
        assert archive.bytes_read == 0


def test_an_encrypted_member_is_not_read(tmp_path: Path) -> None:
    path = make_zip(tmp_path / "enc.zip", {MAIN: b"{}"})
    raw = bytearray(path.read_bytes())
    # zipfile resets the flag when writing, so set the "encrypted" bit in the headers by hand
    raw[raw.index(b"PK") + 6] |= 0x1  # local header, general purpose flags
    raw[raw.index(b"PK") + 8] |= 0x1  # central directory entry
    path.write_bytes(bytes(raw))
    with BulkArchive(path) as opened:
        with pytest.raises(ArchiveRejected) as raised:
            opened.read(MAIN)
        assert raised.value.reason is RejectionReason.ENCRYPTED


def test_limits_must_make_sense() -> None:
    with pytest.raises(ValueError):
        ArchiveLimits(max_member_bytes=0)
    with pytest.raises(ValueError):
        ArchiveLimits(max_ratio=-1)
    with pytest.raises(ValueError):
        ArchiveLimits(ratio_floor_bytes=-1)
