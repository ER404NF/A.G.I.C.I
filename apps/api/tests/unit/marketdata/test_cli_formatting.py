"""``reference-data refresh``'s report formatting (M4.122) — pure, no DB/network.

Added after a real bug only live testing caught: ``_capture``-based CLI integration tests
intercept ``work`` before ``_with_factory`` returns, so they never exercise what happens to the
reports AFTER that point. A real `trading-platform reference-data refresh --all` run crashed here
(``asdict()`` was called twice on the same nested ``ReferenceWrite`` — the outer ``asdict(report)``
call already recurses into it) despite every integration test passing. The formatting logic is
pulled out into ``_format_reference_reports`` specifically so this path has direct coverage too.
"""

from __future__ import annotations

import json

from trading_platform.marketdata.cli import _format_reference_reports
from trading_platform.marketdata.reference import ReferenceWrite
from trading_platform.marketdata.reference_fetch import ReferenceFetchReport


def test_json_output_is_valid_json_with_a_plain_nested_write_dict() -> None:
    reports = [
        ReferenceFetchReport(
            source="ecb",
            url="https://data-api.ecb.europa.eu/service/...",
            fetched=True,
            total_rows=3,
            unparsable=0,
            write=ReferenceWrite(new=3, revised=0, unchanged=0),
            warning_count=0,
        )
    ]
    parsed = json.loads(_format_reference_reports(reports, as_json=True))
    assert parsed[0]["write"] == {"new": 3, "revised": 0, "unchanged": 0}


def test_text_output_reports_rows_and_write_counts() -> None:
    reports = [
        ReferenceFetchReport(
            source="ecb",
            url="x",
            fetched=True,
            total_rows=3,
            unparsable=1,
            write=ReferenceWrite(new=2, revised=1, unchanged=0),
            warning_count=1,
        )
    ]
    text = _format_reference_reports(reports, as_json=False)
    assert text == "ecb          rows=3 unparsable=1 new=2 revised=1 unchanged=0"


def test_text_output_shows_not_modified_when_nothing_was_fetched() -> None:
    reports = [ReferenceFetchReport(source="us_treasury", url="x", fetched=False)]
    text = _format_reference_reports(reports, as_json=False)
    assert text == "us_treasury  not modified since the last fetch"


def test_text_output_shows_the_error_without_touching_write() -> None:
    reports = [ReferenceFetchReport(source="ecb", url="x", fetched=False, error="HTTP 503")]
    text = _format_reference_reports(reports, as_json=False)
    assert text == "ecb          ERROR: HTTP 503"
