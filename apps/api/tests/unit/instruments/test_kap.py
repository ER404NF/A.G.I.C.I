"""KAP manual snapshot parsing and staging (M3.2.8, M3.13). Fixtures are synthetic."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from trading_platform.instruments.anomaly import evaluate_anomaly_gates
from trading_platform.instruments.parsers.common import NotADataFileError, SchemaMismatchError
from trading_platform.instruments.parsers.kap import (
    parse_kap_csv,
    parse_kap_html,
    parse_kap_snapshot,
)
from trading_platform.instruments.sources.base import RawSnapshot
from trading_platform.instruments.sources.us_listed import (
    BIST_MIC,
    KAP_SOURCE_ID,
    analyze_snapshot,
    stage_snapshot,
    validate_snapshot,
)

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 9, 21, tzinfo=UTC)


def _read(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _snap(content: bytes) -> RawSnapshot:
    return RawSnapshot(KAP_SOURCE_ID, "file:///kap", content, NOW, "kap.html")


def test_html_table_is_parsed_as_data_and_turkish_letters_are_preserved() -> None:
    result = parse_kap_html(_read("kap_companies.html"))
    codes = [r.code for r in result.records]
    assert codes == ["ASELX", "SISEX", "TURKX", "KOCEX"]
    assert result.total_rows == 5
    assert result.unparsable == 1  # the lower-case code row
    by_code = {r.code: r for r in result.records}
    assert by_code["SISEX"].company_name == "ŞİŞE VE CAM Örnek FABRİKALARI A.Ş."
    assert by_code["SISEX"].province == "İSTANBUL"
    assert by_code["ASELX"].audit_company == "Örnek Bağımsız Denetim A.Ş."
    assert by_code["TURKX"].audit_company is None


def test_script_content_and_navigation_tables_never_leak_into_records() -> None:
    result = parse_kap_html(_read("kap_companies.html"))
    text = " ".join(f"{r.code} {r.company_name}" for r in result.records)
    assert "EVIL" not in text and "ZZZZZ" not in text and "Menü" not in text


def test_csv_parses_and_matches_the_html_result() -> None:
    csv_result = parse_kap_csv(_read("kap_companies.csv"))
    html_result = parse_kap_html(_read("kap_companies.html"))
    assert [(r.code, r.company_name) for r in csv_result.records] == [
        (r.code, r.company_name) for r in html_result.records
    ]


def test_auto_detection_and_turkish_header_variants() -> None:
    assert len(parse_kap_snapshot(_read("kap_companies.csv")).records) == 4
    assert len(parse_kap_snapshot(_read("kap_companies.html")).records) == 4
    turkish = (
        "<table><tr><th>KODU</th><th>ŞİRKET ÜNVANI</th><th>Şehir</th>"
        "<th>BAĞIMSIZ DENETİM KURULUŞU</th></tr>"
        "<tr><td>ABCDE</td><td>Örnek A.Ş.</td><td>İZMİR</td><td>Denetim</td></tr></table>"
    ).encode()
    record = parse_kap_html(turkish).records[0]
    assert (record.code, record.province, record.audit_company) == ("ABCDE", "İZMİR", "Denetim")


@pytest.mark.parametrize(
    ("body", "error"),
    [
        (b"", NotADataFileError),
        (b"   \n", NotADataFileError),
        (b"\x00\x01\x02", NotADataFileError),
        (b"\xff\xfe\xfa", NotADataFileError),
        (b"<html><body>Access denied</body></html>", SchemaMismatchError),  # error page
        (b"<html><table><tr><td>x</td></tr></table></html>", SchemaMismatchError),
        (b"code,company_name\nAAAA,X\n", SchemaMismatchError),  # missing columns
        (b"foo,bar\n1,2\n", SchemaMismatchError),
    ],
)
def test_malformed_and_error_pages_fail_closed(body: bytes, error: type[Exception]) -> None:
    with pytest.raises(error):
        parse_kap_snapshot(body)


def test_invalid_rows_are_counted_not_silently_kept() -> None:
    body = (
        b"code,company_name,province,audit_company\n"
        b"GOOD1,Good Co,ANKARA,\n"
        b"bad,Lowercase Co,,\n"
        b",Blank Code,,\n"
        b"GOOD1,Duplicate Code Co,,\n"
        b"NONAM,,,\n"
        b"TOOLONGCODE,Too Long,,\n"
    )
    result = parse_kap_csv(body)
    assert [r.code for r in result.records] == ["GOOD1"]
    assert result.unparsable == 5
    assert result.unparsable_ratio == pytest.approx(5 / 6)


def test_staging_targets_borsa_istanbul_and_carries_the_coverage_caveat() -> None:
    records = {
        r.source_key: r for r in stage_snapshot(KAP_SOURCE_ID, _snap(_read("kap_companies.csv")))
    }
    assert set(records) == {"ASELX", "SISEX", "TURKX", "KOCEX"}
    sise = records["SISEX"]
    assert sise.parsed_exchange == BIST_MIC == "XIST"
    assert sise.parsed_name == "ŞİŞE VE CAM Örnek FABRİKALARI A.Ş."
    assert sise.parsed_type == "EQUITY_COMMON"
    assert sise.raw_record["classification_confidence"] == "0.70"  # directory-derived, not verified
    assert "KAP_COMPANY_DIRECTORY_ROW" in sise.parser_warnings
    assert sise.raw_record["province"] == "İSTANBUL"


def test_validation_and_anomaly_gates_catch_a_bad_snapshot() -> None:
    assert validate_snapshot(KAP_SOURCE_ID, _snap(_read("kap_companies.csv"))).ok
    error_page = _snap(b"<html><body>Please verify you are human</body></html>")
    assert not validate_snapshot(KAP_SOURCE_ID, error_page).ok
    facts = analyze_snapshot(KAP_SOURCE_ID, error_page)
    assert evaluate_anomaly_gates(facts).blocked

    # a count collapse against the previous full snapshot is blocked (spec test 026)
    good = analyze_snapshot(KAP_SOURCE_ID, _snap(_read("kap_companies.csv")))
    collapsed = type(good)(
        record_count=10,
        total_rows=10,
        unparsable_rows=0,
        previous_record_count=756,
    )
    assert "RECORD_COUNT_DROP" in evaluate_anomaly_gates(collapsed).summary()
