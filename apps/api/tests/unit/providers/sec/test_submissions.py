import json
from pathlib import Path

import pytest

from trading_platform.data_sources.providers.sec.submissions import (
    parse_submissions,
    submissions_url,
)
from trading_platform.data_sources.raw_model import ProviderSchemaDrift

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "sec"


def test_submissions_url_uses_zero_padded_cik() -> None:
    assert submissions_url(320193) == "https://data.sec.gov/submissions/CIK0000320193.json"


def test_parse_submissions_zips_recent_filings_into_rows() -> None:
    payload = json.loads((FIXTURES / "aapl_submissions.json").read_text(encoding="utf-8"))
    submissions = parse_submissions(payload)

    assert submissions.cik == "0000320193"
    assert submissions.name == "Apple Inc."
    assert submissions.tickers == ["AAPL"]
    assert len(submissions.recent_filings) == 2

    latest = submissions.recent_filings[0]
    assert latest.accession_number == "0000320193-26-000010"
    assert latest.form_type == "10-Q"
    assert latest.report_date == "2026-06-30"
    assert latest.accepted_at == "2026-08-01T16:30:00.000Z"


# ---- the whole payload is validated, not just the keys we pick (M0.46) -----------------------


def _payload() -> dict:
    return json.loads((FIXTURES / "aapl_submissions.json").read_text(encoding="utf-8"))


def test_every_documented_recent_column_is_accepted_and_the_rows_still_zip() -> None:
    payload = _payload()
    recent = payload["filings"]["recent"]
    recent.update(
        {
            "act": ["34", "34"],
            "fileNumber": ["001-36743", "001-36743"],
            "filmNumber": ["261100001", "261100002"],
            "items": ["", "2.02,9.01"],
            "core_type": ["10-Q", "10-Q"],
            "size": [8321456, 8120001],
            "isXBRL": [1, 1],
            "isInlineXBRL": [1, 1],
            "primaryDocDescription": ["10-Q", "10-Q"],
        }
    )
    submissions = parse_submissions(payload)
    assert [f.accession_number for f in submissions.recent_filings] == [
        "0000320193-26-000010",
        "0000320193-26-000009",
    ]


def test_a_column_the_model_does_not_know_raises_naming_it_but_not_its_values() -> None:
    payload = _payload()
    payload["filings"]["recent"]["brandNewColumn"] = ["SECRET-VALUE-1", "SECRET-VALUE-2"]
    with pytest.raises(ProviderSchemaDrift) as raised:
        parse_submissions(payload)
    message = str(raised.value)
    assert "brandNewColumn" in message and "sec_edgar" in message
    assert "SECRET-VALUE" not in message
    assert raised.value.problems == (("brandNewColumn", "extra_forbidden"),)


def test_a_required_column_that_is_missing_raises() -> None:
    payload = _payload()
    del payload["filings"]["recent"]["primaryDocument"]
    with pytest.raises(ProviderSchemaDrift) as raised:
        parse_submissions(payload)
    assert ("primaryDocument", "missing") in raised.value.problems


def test_a_column_of_the_wrong_type_raises() -> None:
    payload = _payload()
    payload["filings"]["recent"]["form"] = [10, 10]
    with pytest.raises(ProviderSchemaDrift):
        parse_submissions(payload)


def test_a_column_shorter_than_the_others_is_a_truncated_response_not_missing_values() -> None:
    payload = _payload()
    payload["filings"]["recent"]["reportDate"] = ["2026-06-30"]  # two filings, one date
    with pytest.raises(ValueError, match="unequal length") as raised:
        parse_submissions(payload)
    assert "reportDate=1" in str(raised.value)


def test_a_required_column_shorter_than_the_accession_list_raises() -> None:
    payload = _payload()
    payload["filings"]["recent"]["form"] = ["10-Q"]
    with pytest.raises(ValueError, match="unequal length"):
        parse_submissions(payload)


def test_an_absent_optional_column_means_no_value_not_an_error() -> None:
    payload = _payload()
    del payload["filings"]["recent"]["reportDate"]
    del payload["filings"]["recent"]["acceptanceDateTime"]
    rows = parse_submissions(payload).recent_filings
    assert [(r.report_date, r.accepted_at) for r in rows] == [(None, None), (None, None)]


def test_an_empty_date_string_in_an_optional_column_is_no_value() -> None:
    payload = _payload()
    payload["filings"]["recent"]["reportDate"] = ["", "2026-03-31"]
    rows = parse_submissions(payload).recent_filings
    assert [r.report_date for r in rows] == [None, "2026-03-31"]


def test_a_required_column_that_is_present_but_empty_is_a_truncated_response() -> None:
    payload = _payload()
    payload["filings"]["recent"]["form"] = []
    with pytest.raises(ValueError, match="unequal length") as raised:
        parse_submissions(payload)
    assert "form=0" in str(raised.value)


def test_numbers_sent_as_text_are_drift_not_quietly_converted() -> None:
    payload = _payload()
    payload["filings"]["recent"]["size"] = ["8321456", "8120001"]
    with pytest.raises(ProviderSchemaDrift):
        parse_submissions(payload)
