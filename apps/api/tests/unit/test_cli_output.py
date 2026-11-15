"""A command that succeeded must not die printing its report because of the console's encoding."""

from __future__ import annotations

import argparse
import io
import sys

import pytest

from trading_platform import cli


def cp1252_stdout() -> io.TextIOWrapper:
    # what a pipe on Windows usually is: strict, and unable to show an arrow
    return io.TextIOWrapper(
        io.BytesIO(), encoding="cp1252", errors="strict", newline="\n", write_through=True
    )


def test_a_stream_that_cannot_show_a_character_shows_a_question_mark_instead(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = cp1252_stdout()
    monkeypatch.setattr(sys, "stdout", stream)
    with pytest.raises(UnicodeEncodeError):  # the failure this guards against is real
        print("persisted \u2192 WebSocket")
    cli._keep_output_printable()
    print("persisted \u2192 WebSocket")
    assert stream.buffer.getvalue().endswith(b"persisted ? WebSocket\n")  # type: ignore[attr-defined]


def test_main_makes_the_output_printable_before_a_command_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = cp1252_stdout()
    monkeypatch.setattr(sys, "stdout", stream)

    class Parser:
        def parse_args(self, argv: list[str] | None) -> argparse.Namespace:
            return argparse.Namespace(func=lambda _args: print("a \u2192 b") or 0)

    monkeypatch.setattr(cli, "build_parser", lambda: Parser())
    assert cli.main([]) == 0
    assert stream.buffer.getvalue() == b"a ? b\n"  # type: ignore[attr-defined]
