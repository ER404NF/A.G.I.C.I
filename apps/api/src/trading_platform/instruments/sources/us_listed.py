"""Listing-directory sources -> neutral staging records (M3.2, M3.16).

Covers the U.S. directories (Nasdaq Trader, SEC) and the manual KAP BIST company snapshot;
the module name is historical.

Pure functions from a stored snapshot's bytes to ``SourceInstrumentRecord`` rows.
Nothing here touches the database or the network; acquisition is injected
through ``Fetcher`` so tests never need a live connection and callers keep the
"no DB transaction across a download" rule (M3.7.1).

A ``source_key`` is the stable per-source identity of a row (never a canonical
id): the ACT symbol for ``otherlisted``, the symbol for ``nasdaqlisted`` and
``cik:ticker`` for SEC, so re-imports of the same file update, not duplicate.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Protocol

from trading_platform.instruments.anomaly import SnapshotFacts
from trading_platform.instruments.classification import classify_us_listing
from trading_platform.instruments.parsers.common import (
    NotADataFileError,
    ParseResult,
    SchemaMismatchError,
)
from trading_platform.instruments.parsers.iso_mic import (
    ISO_MIC_PARSER_ID,
    parse_iso_mic,
)
from trading_platform.instruments.parsers.iso_mic import PARSER_VERSION as ISO_MIC_PARSER_VERSION
from trading_platform.instruments.parsers.kap import (
    KAP_PARSER_ID,
    parse_kap_snapshot,
)
from trading_platform.instruments.parsers.kap import PARSER_VERSION as KAP_PARSER_VERSION
from trading_platform.instruments.parsers.nasdaq_pipe import (
    NASDAQ_LISTED_PARSER_ID,
    NASDAQ_OTHERLISTED_PARSER_ID,
    PARSER_VERSION,
    parse_nasdaq_listed,
    parse_nasdaq_otherlisted,
)
from trading_platform.instruments.parsers.sec_json import (
    SEC_PARSER_ID,
    parse_sec_company_tickers_exchange,
)
from trading_platform.instruments.sources.base import (
    RawSnapshot,
    SourceInstrumentRecord,
    ValidationResult,
)
from trading_platform.instruments.sources.reference_sources import (
    REFERENCE_PARSER_VERSIONS,
    REFERENCE_PARSERS,
    stage_reference,
)

NASDAQ_LISTED_SOURCE_ID = "nasdaq_listed"
NASDAQ_OTHER_LISTED_SOURCE_ID = "nasdaq_other_listed"
SEC_SOURCE_ID = "sec_company_tickers_exchange"
KAP_SOURCE_ID = "kap_bist_companies"
ISO_MIC_SOURCE_ID = "iso_mic"
BIST_MIC = "XIST"
KAP_PRIMARY_CODE = "KAP_COMPANY_DIRECTORY_ROW"

DEFAULT_OTHER_LISTED_MIC: Mapping[str, str] = {
    "N": "XNYS",
    "A": "XASE",
    "P": "ARCX",
    "Z": "BATS",
    "V": "IEXG",
}
NASDAQ_MIC = "XNAS"

UNMAPPED_EXCHANGE = "UNMAPPED_EXCHANGE_CODE"
TEST_ISSUE = "TEST_ISSUE"


class Fetcher(Protocol):
    """Returns the response body plus conditional-request headers."""

    async def __call__(
        self, url: str, *, etag: str | None, last_modified: str | None
    ) -> tuple[bytes, Mapping[str, str]]: ...


def stage_nasdaq_listed(snapshot: RawSnapshot) -> list[SourceInstrumentRecord]:
    result = parse_nasdaq_listed(snapshot.content)
    records: list[SourceInstrumentRecord] = []
    for row in result.records:
        classification = classify_us_listing(row.security_name, etf_flag=row.etf)
        warnings = list(classification.warnings)
        if row.test_issue:
            warnings.append(TEST_ISSUE)
        records.append(
            SourceInstrumentRecord(
                source_id=NASDAQ_LISTED_SOURCE_ID,
                source_key=row.symbol,
                raw_record={
                    "symbol": row.symbol,
                    "security_name": row.security_name,
                    "market_category": row.market_category,
                    "test_issue": row.test_issue,
                    "financial_status": row.financial_status,
                    "round_lot_size": row.round_lot_size,
                    "etf": row.etf,
                    "next_shares": row.next_shares,
                    "classification_source": classification.source,
                    "classification_confidence": str(classification.confidence),
                },
                parsed_symbol=row.symbol,
                parsed_name=row.security_name,
                parsed_type=classification.instrument_type.value,
                parsed_exchange=NASDAQ_MIC,
                parsed_status="TEST" if row.test_issue else "LISTED",
                parser_warnings=tuple(warnings),
            )
        )
    return records


def stage_nasdaq_other_listed(
    snapshot: RawSnapshot, exchange_to_mic: Mapping[str, str] | None = None
) -> list[SourceInstrumentRecord]:
    mapping = exchange_to_mic or DEFAULT_OTHER_LISTED_MIC
    result = parse_nasdaq_otherlisted(snapshot.content)
    records: list[SourceInstrumentRecord] = []
    for row in result.records:
        classification = classify_us_listing(row.security_name, etf_flag=row.etf)
        warnings = list(classification.warnings)
        mic = mapping.get(row.exchange_code)
        if mic is None:
            warnings.append(UNMAPPED_EXCHANGE)
        if row.test_issue:
            warnings.append(TEST_ISSUE)
        records.append(
            SourceInstrumentRecord(
                source_id=NASDAQ_OTHER_LISTED_SOURCE_ID,
                source_key=row.act_symbol,
                raw_record={
                    "act_symbol": row.act_symbol,
                    "security_name": row.security_name,
                    "exchange": row.exchange_code,
                    "cqs_symbol": row.cqs_symbol,
                    "etf": row.etf,
                    "round_lot_size": row.round_lot_size,
                    "test_issue": row.test_issue,
                    "nasdaq_symbol": row.nasdaq_symbol,
                    "classification_source": classification.source,
                    "classification_confidence": str(classification.confidence),
                },
                parsed_symbol=row.act_symbol,
                parsed_name=row.security_name,
                parsed_type=classification.instrument_type.value,
                parsed_exchange=mic,
                parsed_status="TEST" if row.test_issue else "LISTED",
                parser_warnings=tuple(warnings),
            )
        )
    return records


def stage_sec_company_tickers(snapshot: RawSnapshot) -> list[SourceInstrumentRecord]:
    result = parse_sec_company_tickers_exchange(snapshot.content)
    return [
        SourceInstrumentRecord(
            source_id=SEC_SOURCE_ID,
            source_key=f"{row.cik}:{row.ticker}",
            raw_record={
                "cik": row.cik,
                "name": row.name,
                "ticker": row.ticker,
                "exchange": row.exchange,
            },
            parsed_symbol=row.ticker,
            parsed_name=row.name,
            parsed_type=None,  # SEC does not classify the security type
            parsed_exchange=row.exchange,
            parsed_status="LISTED",
        )
        for row in result.records
    ]


def stage_iso_mic(snapshot: RawSnapshot) -> list[SourceInstrumentRecord]:
    """One row per MIC. These describe VENUES, never instruments."""

    result = parse_iso_mic(snapshot.content)
    return [
        SourceInstrumentRecord(
            source_id=ISO_MIC_SOURCE_ID,
            source_key=row.mic,
            raw_record={
                "mic": row.mic,
                "operating_mic": row.operating_mic,
                "mic_type": row.mic_type,
                "name": row.name,
                "country_code": row.country_code,
                "status": row.status,
                "legal_entity_name": row.legal_entity_name,
                "lei": row.lei,
                "market_category": row.market_category,
                "acronym": row.acronym,
                "city": row.city,
                "website": row.website,
            },
            parsed_symbol=row.mic,
            parsed_name=row.name,
            parsed_type=None,
            parsed_exchange=row.mic,
            parsed_status=row.status,
        )
        for row in result.records
    ]


def stage_kap_companies(snapshot: RawSnapshot) -> list[SourceInstrumentRecord]:
    """One row per KAP company code. The KAP page is a company/current-code directory, so the
    security class is NOT known: rows are staged as common equity at 0.70 (a directory-derived
    label, not a verified one) and flagged so a reviewer can see the caveat."""

    result = parse_kap_snapshot(snapshot.content)
    return [
        SourceInstrumentRecord(
            source_id=KAP_SOURCE_ID,
            source_key=row.code,
            raw_record={
                "code": row.code,
                "company_name": row.company_name,
                "province": row.province,
                "audit_company": row.audit_company,
                "classification_source": "kap_company_directory",
                "classification_confidence": "0.70",
            },
            parsed_symbol=row.code,
            parsed_name=row.company_name,
            parsed_type="EQUITY_COMMON",
            parsed_exchange=BIST_MIC,
            parsed_status="LISTED",
            parser_warnings=(KAP_PRIMARY_CODE,),
        )
        for row in result.records
    ]


_PARSERS: dict[str, tuple[str, Callable[[bytes], ParseResult[Any]]]] = {
    NASDAQ_LISTED_SOURCE_ID: (NASDAQ_LISTED_PARSER_ID, parse_nasdaq_listed),
    NASDAQ_OTHER_LISTED_SOURCE_ID: (NASDAQ_OTHERLISTED_PARSER_ID, parse_nasdaq_otherlisted),
    SEC_SOURCE_ID: (SEC_PARSER_ID, parse_sec_company_tickers_exchange),
    KAP_SOURCE_ID: (KAP_PARSER_ID, parse_kap_snapshot),
    ISO_MIC_SOURCE_ID: (ISO_MIC_PARSER_ID, parse_iso_mic),
    **REFERENCE_PARSERS,
}

PARSER_VERSIONS: Mapping[str, str] = {
    NASDAQ_LISTED_SOURCE_ID: PARSER_VERSION,
    NASDAQ_OTHER_LISTED_SOURCE_ID: PARSER_VERSION,
    SEC_SOURCE_ID: "1",
    KAP_SOURCE_ID: KAP_PARSER_VERSION,
    ISO_MIC_SOURCE_ID: ISO_MIC_PARSER_VERSION,
    **REFERENCE_PARSER_VERSIONS,
}


def validate_snapshot(source_id: str, snapshot: RawSnapshot) -> ValidationResult:
    """Run the source's parser purely to decide whether the body is the expected
    file. Any ``ValueError`` from the parsers (schema mismatch, HTML body, ...)
    becomes a failed validation with the reason attached."""

    try:
        _, parse = _PARSERS[source_id]
    except KeyError:
        return ValidationResult(False, (f"unknown source {source_id!r}",))
    try:
        parse(snapshot.content)
    except ValueError as exc:
        return ValidationResult(False, (f"{type(exc).__name__}: {exc}",))
    return ValidationResult(True)


def analyze_snapshot(source_id: str, snapshot: RawSnapshot) -> SnapshotFacts:
    """Facts for the anomaly gates (M3.7.3). Wrong header / non-data bodies become
    ``header_ok`` / ``body_is_data`` = False rather than exceptions, so the caller can
    record a REJECTED snapshot with every reason."""

    try:
        _, parse = _PARSERS[source_id]
    except KeyError as exc:
        raise ValueError(f"unknown source {source_id!r}") from exc
    try:
        result = parse(snapshot.content)
    except NotADataFileError:
        return SnapshotFacts(record_count=0, total_rows=0, unparsable_rows=0, body_is_data=False)
    except SchemaMismatchError:
        return SnapshotFacts(record_count=0, total_rows=0, unparsable_rows=0, header_ok=False)
    symbols_all_bad = (
        not result.records
        and result.total_rows > 0
        and all("symbol" in warning.message.lower() for warning in result.warnings)
    )
    return SnapshotFacts(
        record_count=len(result.records),
        total_rows=result.total_rows,
        unparsable_rows=result.unparsable,
        symbols_all_bad=symbols_all_bad,
    )


def stage_snapshot(source_id: str, snapshot: RawSnapshot) -> list[SourceInstrumentRecord]:
    if source_id == NASDAQ_LISTED_SOURCE_ID:
        return stage_nasdaq_listed(snapshot)
    if source_id == NASDAQ_OTHER_LISTED_SOURCE_ID:
        return stage_nasdaq_other_listed(snapshot)
    if source_id == SEC_SOURCE_ID:
        return stage_sec_company_tickers(snapshot)
    if source_id == KAP_SOURCE_ID:
        return stage_kap_companies(snapshot)
    if source_id == ISO_MIC_SOURCE_ID:
        return stage_iso_mic(snapshot)
    if source_id in REFERENCE_PARSERS:
        return stage_reference(source_id, snapshot)
    raise ValueError(f"unknown source {source_id!r}")


def parser_id_for(source_id: str) -> str:
    try:
        return _PARSERS[source_id][0]
    except KeyError as exc:
        raise ValueError(f"unknown source {source_id!r}") from exc
