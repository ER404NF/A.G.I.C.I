"""M8 ingestion end to end on real PostgreSQL: raw bytes first, idempotent, provenance kept."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select

from trading_platform.fundamentals.ingestion.jobs import (
    IngestionFailedError,
    ingest_companyfacts,
    ingest_submissions,
)
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.fundamentals.models import (
    RawArtifactRow,
    RawFinancialFactRow,
    RegulatoryFiling,
)
from trading_platform.instruments.enums import IssuerIdentifierType
from trading_platform.instruments.models import Issuer, IssuerIdentifier

T0 = datetime(2026, 8, 2, 12, 0, tzinfo=UTC)
ACC_Q = "0000320193-26-000123"
ACC_K = "0000320193-25-000106"
URL = "https://data.sec.gov/submissions/CIK0000320193.json"
BAD_FACTS = b'{"cik": 1, "facts": {"us-gaap": {"X": {"units": {"USD": [{"val": "1"}]}}}}}'


def submissions_bytes(
    *, accepted: str = "2026-08-01T16:30:00.000Z", cik: object = "320193"
) -> bytes:
    return json.dumps(
        {
            "cik": cik,
            "name": "Apple Inc.",
            "tickers": ["AAPL"],
            "filings": {
                "recent": {
                    "accessionNumber": [ACC_Q, ACC_K],
                    "filingDate": ["2026-08-01", "2025-10-31"],
                    "reportDate": ["2026-06-30", "2025-09-27"],
                    "acceptanceDateTime": [accepted, "2025-10-31T18:00:00.000Z"],
                    "form": ["10-Q", "10-K"],
                    "primaryDocument": ["aapl-20260630.htm", "aapl-20250927.htm"],
                }
            },
        }
    ).encode()


def facts_bytes() -> bytes:
    def entry(accn: str, val: str, **extra: str) -> str:
        fields = {"end": "2026-06-30", "accn": accn, "form": "10-Q", "filed": "2026-08-01", **extra}
        body = ", ".join(f'"{k}": "{v}"' for k, v in fields.items())
        return "{" + body + f', "val": {val}, "fy": 2026, "fp": "Q3"' + "}"

    return (
        '{"cik": 320193, "facts": {"us-gaap": {'
        '"EarningsPerShareBasic": {"label": "EPS", "units": {"USD/shares": ['
        + entry(ACC_Q, "1.50", start="2026-04-01")
        + "]}}, "
        '"Assets": {"label": "Assets", "units": {"USD": ['
        + entry(ACC_Q, "352583000000")
        + ", "
        + entry("0000320193-24-000050", "300000000000", end="2024-06-29")
        + "]}}}}}"
    ).encode()


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


async def count(session, model) -> int:  # type: ignore[no-untyped-def]
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_submissions_are_stored_raw_then_parsed_and_rerunning_changes_nothing(
    factory,
    store,  # type: ignore[no-untyped-def]
) -> None:
    async with factory() as session:
        first = await ingest_submissions(
            session, store, content=submissions_bytes(), source_url=URL, retrieved_at=T0
        )
        await session.commit()
    assert (first.inserted, first.updated, first.unchanged) == (2, 0, 0)

    async with factory() as session:
        again = await ingest_submissions(
            session,
            store,
            content=submissions_bytes(),
            source_url=URL,
            retrieved_at=T0 + timedelta(days=1),
        )
        await session.commit()
        assert (again.inserted, again.updated, again.unchanged) == (0, 0, 2)
        assert await count(session, RegulatoryFiling) == 2
        assert await count(session, Issuer) == 1
        assert await count(session, RawArtifactRow) == 2  # one record per fetch
        filing = (
            await session.execute(
                select(RegulatoryFiling).where(RegulatoryFiling.source_filing_id == ACC_Q)
            )
        ).scalar_one()
    assert filing.first_observed_at == T0  # never moves on a re-run
    assert filing.filed_date == date(2026, 8, 1)
    assert filing.accepted_at == datetime(2026, 8, 1, 16, 30, tzinfo=UTC)
    assert filing.report_period_end == date(2026, 6, 30)
    assert filing.primary_document_url == (
        "https://www.sec.gov/Archives/edgar/data/320193/000032019326000123/aapl-20260630.htm"
    )
    assert filing.parse_status == "PARSED" and filing.parser_version == "sec-submissions-1"


async def test_nested_form4_document_preserves_batch_and_first_observation(
    factory,
    store,  # type: ignore[no-untyped-def]
) -> None:
    payload = json.loads(submissions_bytes())
    recent = payload["filings"]["recent"]
    recent["form"] = ["4", "10-Q"]
    recent["primaryDocument"] = ["xslF345X06/form4.xml", "quarter.htm"]
    content = json.dumps(payload).encode()
    for observed in (T0, T0 + timedelta(days=1)):
        async with factory() as session:
            result = await ingest_submissions(
                session, store, content=content, source_url=URL, retrieved_at=observed
            )
            await session.commit()
            if observed == T0:
                assert result.inserted == 2
            else:
                assert result.unchanged == 2
    async with factory() as session:
        rows = {r.form_type: r for r in await session.scalars(select(RegulatoryFiling))}
        assert rows["4"].primary_document == "xslF345X06/form4.xml"
        assert rows["4"].primary_document_url is None
        assert rows["10-Q"].primary_document_url == (
            "https://www.sec.gov/Archives/edgar/data/320193/000032019325000106/quarter.htm"
        )
        assert rows["4"].first_observed_at == rows["10-Q"].first_observed_at == T0


async def test_a_corrected_filing_is_updated_but_first_observed_at_stays(
    factory,
    store,  # type: ignore[no-untyped-def]
) -> None:
    async with factory() as session:
        await ingest_submissions(
            session, store, content=submissions_bytes(), source_url=URL, retrieved_at=T0
        )
        await session.commit()
    async with factory() as session:
        later = T0 + timedelta(days=3)
        result = await ingest_submissions(
            session,
            store,
            content=submissions_bytes(accepted="2026-08-01T16:31:00.000Z"),
            source_url=URL,
            retrieved_at=later,
        )
        await session.commit()
        row = (
            await session.execute(
                select(RegulatoryFiling).where(RegulatoryFiling.source_filing_id == ACC_Q)
            )
        ).scalar_one()
    assert (result.inserted, result.updated, result.unchanged) == (0, 1, 1)
    assert row.accepted_at == datetime(2026, 8, 1, 16, 31, tzinfo=UTC)
    assert row.first_observed_at == T0


async def test_raw_facts_keep_exact_values_and_are_not_duplicated(
    factory,
    store,  # type: ignore[no-untyped-def]
) -> None:
    async with factory() as session:
        first = await ingest_companyfacts(
            session,
            store,
            content=facts_bytes(),
            source_url="https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json",
            retrieved_at=T0,
            issuer_name="Apple Inc.",
        )
        await session.commit()
    assert (first.facts_seen, first.facts_inserted) == (3, 3)
    async with factory() as session:
        second = await ingest_companyfacts(
            session,
            store,
            content=facts_bytes(),
            source_url="https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json",
            retrieved_at=T0 + timedelta(hours=1),
            issuer_name="Apple Inc.",
        )
        await session.commit()
        assert (second.facts_seen, second.facts_inserted) == (3, 0)
        assert await count(session, RawFinancialFactRow) == 3
        eps = (
            await session.execute(
                select(RawFinancialFactRow).where(
                    RawFinancialFactRow.concept == "EarningsPerShareBasic"
                )
            )
        ).scalar_one()
    assert eps.value_decimal == Decimal("1.50") and str(eps.value_decimal) == "1.50"
    assert eps.unit == "USD/shares" and eps.start_date == date(2026, 4, 1)
    assert eps.end_date == date(2026, 6, 30) and eps.instant_date is None
    assert eps.decimals is None and eps.dimensions == {}
    assert eps.form == "10-Q" and eps.fiscal_period == "Q3" and eps.accession == ACC_Q
    assert eps.raw_artifact_id is not None


async def test_instant_and_duration_facts_are_stored_distinctly(
    factory,
    store,  # type: ignore[no-untyped-def]
) -> None:
    async with factory() as session:
        await ingest_companyfacts(
            session,
            store,
            content=facts_bytes(),
            source_url="u",
            retrieved_at=T0,
            issuer_name="Apple Inc.",
        )
        await session.commit()
        assets = (
            (
                await session.execute(
                    select(RawFinancialFactRow).where(RawFinancialFactRow.concept == "Assets")
                )
            )
            .scalars()
            .all()
        )
    assert {(a.instant_date, a.start_date, a.end_date) for a in assets} == {
        (date(2026, 6, 30), None, None),
        (date(2024, 6, 29), None, None),
    }
    assert {a.value_decimal for a in assets} == {Decimal("352583000000"), Decimal("300000000000")}


async def test_facts_that_arrive_before_their_filing_are_linked_afterwards(
    factory,
    store,  # type: ignore[no-untyped-def]
) -> None:
    async with factory() as session:
        await ingest_companyfacts(
            session,
            store,
            content=facts_bytes(),
            source_url="u",
            retrieved_at=T0,
            issuer_name="Apple Inc.",
        )
        await session.commit()
        unlinked = (
            await session.execute(
                select(func.count()).where(RawFinancialFactRow.filing_id.is_(None))
            )
        ).scalar_one()
        assert unlinked == 3  # no filing metadata yet: kept, with the accession, not dropped
    async with factory() as session:
        await ingest_submissions(
            session, store, content=submissions_bytes(), source_url=URL, retrieved_at=T0
        )
        await session.commit()
        linked = (
            (
                await session.execute(
                    select(RawFinancialFactRow.accession).where(
                        RawFinancialFactRow.filing_id.is_not(None)
                    )
                )
            )
            .scalars()
            .all()
        )
    assert sorted(linked) == [
        ACC_Q,
        ACC_Q,
    ]  # the 2024 accession has no filing row and stays unlinked


async def test_an_unparseable_payload_is_kept_raw_marked_failed_and_writes_nothing_else(
    factory,
    store,
    tmp_path,  # type: ignore[no-untyped-def]
) -> None:
    bad = b'{"cik": 320193, "name": "Apple", "filings": {"recent": {"accessionNumber": ["x"]}}}'
    async with factory() as session:
        with pytest.raises(IngestionFailedError):
            await ingest_submissions(session, store, content=bad, source_url=URL, retrieved_at=T0)
        await session.commit()  # the artifact record is kept on purpose
        artifact = (await session.execute(select(RawArtifactRow))).scalar_one()
        assert artifact.parser_status == "FAILED" and artifact.parser_error
        assert await count(session, RegulatoryFiling) == 0
        assert await count(session, Issuer) == 0
    # the bytes are still on disk, so a parser fix can reprocess without contacting the regulator
    assert (tmp_path / "raw" / artifact.storage_path).read_bytes() == bad

    async with factory() as session:
        with pytest.raises(IngestionFailedError):
            await ingest_companyfacts(
                session,
                store,
                content=BAD_FACTS,
                source_url="u",
                retrieved_at=T0,
                issuer_name="X",
            )
        assert await count(session, RawFinancialFactRow) == 0


async def test_an_issuer_created_by_m3_enrichment_is_reused_not_duplicated(
    factory,
    store,  # type: ignore[no-untyped-def]
) -> None:
    async with factory() as session:
        issuer = Issuer(legal_name="APPLE INC", normalized_name="apple")
        session.add(issuer)
        await session.flush()
        session.add(
            IssuerIdentifier(
                issuer_id=issuer.issuer_id,
                id_type=IssuerIdentifierType.SEC_CIK.value,
                id_value="0000320193",
                source_id="sec_company_tickers_exchange",
            )
        )
        await session.commit()
        existing_id = issuer.issuer_id
    async with factory() as session:
        result = await ingest_submissions(
            session, store, content=submissions_bytes(), source_url=URL, retrieved_at=T0
        )
        await session.commit()
        assert result.issuer_id == existing_id
        assert await count(session, Issuer) == 1


async def test_an_accession_cannot_silently_move_to_another_issuer(
    factory,
    store,  # type: ignore[no-untyped-def]
) -> None:
    async with factory() as session:
        await ingest_submissions(
            session, store, content=submissions_bytes(), source_url=URL, retrieved_at=T0
        )
        await session.commit()
    other = json.loads(submissions_bytes())
    other["cik"] = "789019"
    other["name"] = "Someone Else"
    async with factory() as session:
        with pytest.raises(ValueError, match="another issuer"):
            await ingest_submissions(
                session, store, content=json.dumps(other).encode(), source_url=URL, retrieved_at=T0
            )
