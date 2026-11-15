"""M8 foundation: filing identity, submissions, exact-decimal company facts, raw artifact store."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from trading_platform.fundamentals.domain.facts import PeriodType
from trading_platform.fundamentals.domain.filings import (
    FilingIdentityError,
    base_form,
    is_amendment_form,
    normalize_cik,
    parse_acceptance,
    parse_accession,
    sec_archive_dir,
    sec_document_url,
)
from trading_platform.fundamentals.ingestion.raw_store import (
    ArtifactCorruptError,
    ArtifactTooLargeError,
    ParserStatus,
    RawArtifactStore,
    RawStoreError,
)
from trading_platform.fundamentals.sources.sec.companyfacts import (
    CompanyFactsParseError,
    parse_companyfacts,
)
from trading_platform.fundamentals.sources.sec.submissions import (
    SubmissionsParseError,
    parse_history_shard,
    parse_submissions,
)

ACC = "0000320193-26-000123"
NOW = datetime(2026, 8, 2, 12, 0, tzinfo=UTC)


class TestIdentity:
    def test_cik_is_ten_digits_and_never_a_ticker_or_a_signed_number(self) -> None:
        assert normalize_cik(320193) == "0000320193"
        assert normalize_cik("0000320193") == "0000320193"
        for bad in ("AAPL", "-5", "1.5", "", "12345678901", 0, "0", True, "٣٢٠"):
            with pytest.raises(FilingIdentityError):
                normalize_cik(bad)

    def test_accession_has_two_spellings_of_one_key(self) -> None:
        dashed = parse_accession(ACC)
        compact = parse_accession("000032019326000123")
        assert dashed == compact
        assert dashed.dashed == ACC and dashed.compact == "000032019326000123"
        assert dashed.filer_id == "0000320193" and dashed.year == 2026
        for bad in ("0000320193-26-00012", "abc", "0000320193/26/000123", "", "00003201932600012x"):
            with pytest.raises(FilingIdentityError):
                parse_accession(bad)

    def test_archive_urls_come_from_one_tested_helper(self) -> None:
        assert sec_archive_dir(320193, ACC) == (
            "https://www.sec.gov/Archives/edgar/data/320193/000032019326000123/"
        )
        assert sec_document_url("0000320193", ACC, "aapl-20260630.htm").endswith(
            "/000032019326000123/aapl-20260630.htm"
        )

    @pytest.mark.parametrize(
        "name",
        ["../x.htm", "a/b.htm", "https://evil/x", "", ".hidden", "a b.htm", "x/../y", "a..b"],
    )
    def test_a_hostile_filename_never_becomes_a_url(self, name: str) -> None:
        with pytest.raises(FilingIdentityError):
            sec_document_url(320193, ACC, name)

    def test_acceptance_time_needs_a_zone_and_is_normalised_to_utc(self) -> None:
        assert parse_acceptance("2026-08-01T16:30:00.000Z") == datetime(
            2026, 8, 1, 16, 30, tzinfo=UTC
        )
        assert parse_acceptance("2026-08-01T12:30:00-04:00") == datetime(
            2026, 8, 1, 16, 30, tzinfo=UTC
        )
        for bad in ("2026-08-01T16:30:00", "yesterday", ""):
            with pytest.raises(FilingIdentityError):
                parse_acceptance(bad)

    def test_amendment_forms(self) -> None:
        assert is_amendment_form("10-K/A") and not is_amendment_form("10-K")
        assert base_form("10-Q/A") == "10-Q" and base_form("8-K") == "8-K"


def submissions(**recent_over: object) -> bytes:
    recent: dict[str, list[object]] = {
        "accessionNumber": [ACC, "0000320193-26-000010"],
        "filingDate": ["2026-08-03", "2026-08-01"],
        "reportDate": ["2026-06-30", ""],
        "acceptanceDateTime": ["2026-08-03T21:05:11.000Z", "2026-08-01T16:30:00.000Z"],
        "form": ["10-Q/A", "8-K"],
        "primaryDocument": ["aapl-20260630.htm", "aapl-8k.htm"],
        "items": ["", "2.02,9.01"],
        "isXBRL": [1, 0],
        "isInlineXBRL": [1, 0],
    }
    recent.update(recent_over)  # type: ignore[arg-type]
    return json.dumps(
        {
            "cik": "320193",
            "name": "Apple Inc.",
            "tickers": ["AAPL"],
            "exchanges": ["Nasdaq"],
            "sic": "3571",
            "entityType": "operating",
            "formerNames": [{"name": "Apple Computer Inc", "from": "1977", "to": "2007"}],
            "filings": {
                "recent": recent,
                "files": [
                    {
                        "name": "CIK0000320193-submissions-001.json",
                        "filingFrom": "1994-01-26",
                        "filingTo": "2015-12-31",
                        "filingCount": 812,
                    }
                ],
            },
        }
    ).encode()


class TestSubmissions:
    def test_parses_filings_with_three_distinct_dates(self) -> None:
        snapshot = parse_submissions(submissions())
        assert snapshot.cik == "0000320193" and snapshot.name == "Apple Inc."
        assert snapshot.former_names == ("Apple Computer Inc",)
        amendment, current = snapshot.filings
        assert amendment.accession.dashed == ACC and amendment.is_amendment
        assert amendment.filed_date == date(2026, 8, 3)
        assert amendment.report_period_end == date(2026, 6, 30)
        assert amendment.accepted_at == datetime(2026, 8, 3, 21, 5, 11, tzinfo=UTC)
        assert amendment.is_inline_xbrl is True and current.is_xbrl is False
        assert current.report_period_end is None and current.items == "2.02,9.01"
        assert amendment.items is None  # blank is missing, not an empty string
        assert amendment.primary_document_url() == (
            "https://www.sec.gov/Archives/edgar/data/320193/000032019326000123/aapl-20260630.htm"
        )

    def test_history_shards_are_listed_with_urls(self) -> None:
        (shard,) = parse_submissions(submissions()).shards
        assert shard.url == "https://data.sec.gov/submissions/CIK0000320193-submissions-001.json"
        assert shard.filing_count == 812

    def test_a_short_array_is_an_error_not_a_silent_shift(self) -> None:
        with pytest.raises(SubmissionsParseError, match="filingDate"):
            parse_submissions(submissions(filingDate=["2026-08-03"]))

    def test_a_missing_acceptance_time_stays_missing(self) -> None:
        del_column = submissions(acceptanceDateTime=["", ""])
        assert all(f.accepted_at is None for f in parse_submissions(del_column).filings)

    def test_duplicate_accessions_and_bad_values_are_refused(self) -> None:
        with pytest.raises(SubmissionsParseError, match="twice"):
            parse_submissions(submissions(accessionNumber=[ACC, ACC]))
        with pytest.raises(SubmissionsParseError, match="filing #1"):
            parse_submissions(submissions(filingDate=["not-a-date", "2026-08-01"]))
        with pytest.raises(SubmissionsParseError, match="no form"):
            parse_submissions(submissions(form=["", "8-K"]))
        with pytest.raises(SubmissionsParseError, match="0/1 flag"):
            parse_submissions(submissions(isXBRL=[7, 0]))

    def test_v1_scope_is_a_flag_not_a_filter(self) -> None:
        snapshot = parse_submissions(submissions(form=["10-Q/A", "SC 13G"]))
        assert [f.in_v1_scope for f in snapshot.filings] == [True, False]
        assert len(snapshot.filings) == 2  # the out-of-scope filing is kept

    def test_hostile_payloads(self) -> None:
        for bad in (b"not json", b"[]", b'{"cik": "x", "name": "n"}', b'{"cik": 5}'):
            with pytest.raises(SubmissionsParseError):
                parse_submissions(bad)
        evil = json.loads(submissions())
        evil["filings"]["files"][0]["name"] = "../../etc/passwd"
        with pytest.raises(SubmissionsParseError, match="history file name"):
            parse_submissions(json.dumps(evil).encode())

    def test_a_history_shard_is_the_same_arrays_at_top_level(self) -> None:
        shard = json.dumps(json.loads(submissions())["filings"]["recent"]).encode()
        assert len(parse_history_shard(shard, cik="320193")) == 2
        with pytest.raises(SubmissionsParseError):
            parse_history_shard(b"[]", cik="320193")


def facts_payload(entries: list[dict], *, taxonomy: str = "us-gaap") -> bytes:  # type: ignore[type-arg]
    return (
        '{"cik": 320193, "entityName": "Apple", "facts": {"'
        + taxonomy
        + '": {"Revenues": {"label": "Revenues", "units": {"USD": '
        + json.dumps(entries)
        + "}}}}}"
    ).encode()


def entry(**over: object) -> dict:  # type: ignore[type-arg]
    base = {
        "start": "2026-04-01",
        "end": "2026-06-30",
        "val": 85000000000,
        "accn": ACC,
        "fy": 2026,
        "fp": "Q3",
        "form": "10-Q",
        "filed": "2026-08-01",
    }
    base.update(over)
    return base


class TestCompanyFacts:
    def test_values_are_exact_decimals_never_floats(self) -> None:
        raw = (
            b'{"cik": 320193, "facts": {"us-gaap": {"EarningsPerShareBasic": {"units": {'
            b'"USD/shares": [{"start": "2026-04-01", "end": "2026-06-30", "val": 1.50, '
            b'"accn": "0000320193-26-000123", "fy": 2026, "fp": "Q3", "form": "10-Q", '
            b'"filed": "2026-08-01"}, {"start": "2026-04-01", "end": "2026-06-30", '
            b'"val": 0.1000000000000000055511151231257827, "accn": "0000320193-26-000124", '
            b'"form": "10-Q", "filed": "2026-08-01"}]}}}}}'
        )
        _, facts = parse_companyfacts(raw)
        assert facts[0].value_decimal == Decimal("1.50")
        assert str(facts[0].value_decimal) == "1.50"  # the reported precision is kept
        assert facts[1].value_decimal == Decimal("0.1000000000000000055511151231257827")

    def test_period_type_and_dates_are_kept_exactly_as_filed(self) -> None:
        _, facts = parse_companyfacts(
            facts_payload(
                [entry(), entry(start=None, end="2026-06-30", accn="0000320193-26-000124")]
            )
        )
        duration, instant = facts
        assert duration.period_type is PeriodType.DURATION
        assert (duration.start_date, duration.end_date, duration.instant_date) == (
            date(2026, 4, 1),
            date(2026, 6, 30),
            None,
        )
        assert instant.period_type is PeriodType.INSTANT
        assert (instant.start_date, instant.end_date, instant.instant_date) == (
            None,
            None,
            date(2026, 6, 30),
        )

    def test_provenance_is_preserved_and_nothing_is_invented(self) -> None:
        _, (fact,) = parse_companyfacts(facts_payload([entry(frame="CY2026Q2")]))
        assert fact.unit == "USD" and fact.concept == "Revenues" and fact.taxonomy == "us-gaap"
        assert fact.accession == ACC and fact.form == "10-Q" and fact.filed_date == date(2026, 8, 1)
        assert (fact.fiscal_year, fact.fiscal_period, fact.frame) == (2026, "Q3", "CY2026Q2")
        assert fact.decimals is None and fact.dimensions == {} and fact.context_id is None
        assert fact.value_text is None and fact.is_custom_concept is False
        assert fact.source_locator == f"companyfacts:us-gaap:Revenues:USD:{ACC}"

    def test_company_extensions_are_flagged_custom(self) -> None:
        _, (fact,) = parse_companyfacts(facts_payload([entry()], taxonomy="aapl"))
        assert fact.is_custom_concept is True

    def test_ids_are_deterministic_and_identical_repeats_get_distinct_ids(self) -> None:
        payload = facts_payload([entry(), entry(), entry(val=1)])
        first = [f.source_fact_id for f in parse_companyfacts(payload)[1]]
        again = [f.source_fact_id for f in parse_companyfacts(payload)[1]]
        assert first == again  # re-ingesting the same bytes changes nothing
        assert len(set(first)) == 3  # a genuine repeat is not collapsed and does not collide

    @pytest.mark.parametrize(
        "bad",
        [
            {"val": "85000000000"},
            {"val": True},
            {"val": None},
            {"accn": "not-an-accession"},
            {"end": "2026-13-45"},
            {"end": None},
            {"start": "2026-07-01"},  # starts after it ends
            {"fy": "2026"},
        ],
    )
    def test_invalid_facts_are_refused_with_their_position(self, bad: dict) -> None:  # type: ignore[type-arg]
        with pytest.raises(CompanyFactsParseError, match=r"us-gaap:Revenues\[USD\]\[0\]"):
            parse_companyfacts(facts_payload([entry(**bad)]))

    def test_nan_and_infinity_literals_are_refused(self) -> None:
        for literal in ("NaN", "Infinity", "-Infinity"):
            raw = facts_payload([entry(val="X")]).replace(b'"X"', literal.encode())
            with pytest.raises(CompanyFactsParseError, match="not a valid number"):
                parse_companyfacts(raw)

    def test_structural_problems(self) -> None:
        for bad in (b"nope", b"[]", b'{"cik": 5}', b'{"cik": "x", "facts": {}}'):
            with pytest.raises(CompanyFactsParseError):
                parse_companyfacts(bad)


class TestRawStore:
    def put(self, store: RawArtifactStore, content: bytes = b'{"a": 1}', *, at: datetime = NOW):  # type: ignore[no-untyped-def]
        return store.put(
            content,
            source="SEC",
            source_url="https://data.sec.gov/submissions/CIK0000320193.json",
            retrieved_at=at,
            http_status=200,
            content_type="application/json",
        )

    def test_bytes_are_stored_by_hash_and_read_back_verified(self, tmp_path: Path) -> None:
        store = RawArtifactStore(tmp_path)
        artifact = self.put(store)
        assert artifact.sha256 == hashlib.sha256(b'{"a": 1}').hexdigest()
        assert artifact.byte_length == 8 and artifact.parser_status is ParserStatus.PENDING
        assert artifact.storage_path == (
            f"sha256/{artifact.sha256[:2]}/{artifact.sha256[2:4]}/{artifact.sha256}.bin"
        )
        assert store.read(artifact) == b'{"a": 1}'
        assert store.exists(artifact.sha256)

    def test_the_same_bytes_share_one_file_but_each_fetch_keeps_its_own_record(
        self, tmp_path: Path
    ) -> None:
        store = RawArtifactStore(tmp_path)
        first = self.put(store)
        second = self.put(store, at=datetime(2026, 8, 3, tzinfo=UTC))
        assert first.storage_path == second.storage_path
        assert first.artifact_id != second.artifact_id
        assert self.put(store).artifact_id == first.artifact_id  # the identical fetch is idempotent
        assert len(list(tmp_path.rglob("*.bin"))) == 1

    def test_no_temporary_files_are_left_behind(self, tmp_path: Path) -> None:
        self.put(RawArtifactStore(tmp_path))
        assert list(tmp_path.rglob("*.tmp")) == []

    def test_corruption_is_detected_on_read(self, tmp_path: Path) -> None:
        store = RawArtifactStore(tmp_path)
        artifact = self.put(store)
        (tmp_path / artifact.storage_path).write_bytes(b"tampered")
        with pytest.raises(ArtifactCorruptError):
            store.read(artifact)

    def test_size_limit_and_naive_time_are_refused(self, tmp_path: Path) -> None:
        store = RawArtifactStore(tmp_path, max_bytes=4)
        with pytest.raises(ArtifactTooLargeError):
            self.put(store)
        with pytest.raises(RawStoreError, match="timezone"):
            self.put(RawArtifactStore(tmp_path), at=datetime(2026, 8, 2))

    def test_a_forged_storage_path_cannot_escape_the_root(self, tmp_path: Path) -> None:
        store = RawArtifactStore(tmp_path / "store")
        artifact = self.put(store)
        forged = artifact.__class__(**{**artifact.__dict__, "storage_path": "../outside.bin"})
        with pytest.raises(RawStoreError, match="escapes"):
            store.read(forged)

    def test_parser_status_is_recorded_without_touching_the_bytes(self, tmp_path: Path) -> None:
        store = RawArtifactStore(tmp_path)
        artifact = self.put(store)
        parsed = artifact.with_status(ParserStatus.PARSED)
        assert parsed.parser_status is ParserStatus.PARSED and parsed.sha256 == artifact.sha256
