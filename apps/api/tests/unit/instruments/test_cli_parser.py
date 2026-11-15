"""The instrument-master CLI surface (M3.18) parses; behaviour is covered by the flow tests."""

from __future__ import annotations

import pytest

from trading_platform.cli import build_parser


def _parse(*argv: str):  # type: ignore[no-untyped-def]
    return build_parser().parse_args(list(argv))


def test_import_file_flags() -> None:
    args = _parse(
        "instrument-master",
        "import-file",
        "--source",
        "nasdaq_listed",
        "--file",
        "x.txt",
        "--dry-run",
    )
    assert (args.source, args.file, args.dry_run, args.snapshot_only) == (
        "nasdaq_listed",
        "x.txt",
        True,
        False,
    )


def test_candidates_subcommands_and_json_flag() -> None:
    assert _parse("instrument-master", "candidates", "list").status == "PENDING"
    assert _parse("instrument-master", "candidates", "approve", "abc").candidate_id == "abc"
    assert _parse("instrument-master", "--json", "status").json is True


@pytest.mark.parametrize(
    "argv",
    [
        ["instrument-master"],
        ["instrument-master", "import-file", "--source", "bogus", "--file", "x"],
        ["instrument-master", "candidates"],
    ],
)
def test_invalid_invocations_are_rejected(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        _parse(*argv)
