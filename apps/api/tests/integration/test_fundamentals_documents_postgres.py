"""M8 documents, statements, amendment links, instance facts and the diff as of a moment."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from tests.integration.test_fundamentals_api_postgres import (  # noqa: F401
    K_KNOWN,
    api,
    store,
    world,
)
from tests.integration.test_fundamentals_normalize_postgres import ACC_K, ACC_Q1
from trading_platform.fundamentals.ingestion import repository
from trading_platform.fundamentals.ingestion.documents import (
    fetch_primary_document,
    ingest_document,
    search_chunks,
)
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.fundamentals.models import (
    FilingChunkRow,
    FilingDocumentRow,
    FinancialStatementRow,
    RawFinancialFactRow,
    RegulatoryFiling,
    StatementLineRow,
)
from trading_platform.fundamentals.sources.xbrl_instance import parse_instance
from trading_platform.fundamentals.statements import assemble_statements

HTML = (
    b"<html><head><title>x</title></head><body><script>alert(1)</script>"
    b"<h1>Item 7</h1><p>Revenue was <b>lower</b> this year.</p>"
    b"<table><tr><th>Line</th><th>2026</th></tr><tr><td>Loss</td><td>(1,234)</td></tr></table>"
    b"</body></html>"
)
INSTANCE = b"""<?xml version="1.0"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
  xmlns:us-gaap="http://fasb.org/us-gaap/2026" xmlns:iso4217="http://www.xbrl.org/2003/iso4217">
 <xbrli:context id="c1"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier>
  </xbrli:entity><xbrli:period><xbrli:startDate>2026-01-01</xbrli:startDate>
  <xbrli:endDate>2026-03-31</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
 <us-gaap:Revenues contextRef="c1" unitRef="usd" decimals="-6">0</us-gaap:Revenues>
</xbrli:xbrl>"""


async def _filing(factory: Factory, accession: str) -> RegulatoryFiling:
    async with factory() as session:
        return (
            await session.execute(
                select(RegulatoryFiling).where(RegulatoryFiling.source_filing_id == accession)
            )
        ).scalar_one()


async def test_a_document_is_stored_cut_into_cited_text_and_never_twice(
    factory: Factory,
    store: RawArtifactStore,  # noqa: F811
) -> None:
    await world(factory, store)
    filing = await _filing(factory, ACC_K)

    class Archive:
        def get_filing_document(self, cik, accession, name):  # type: ignore[no-untyped-def]
            return "unused", HTML

    filing = replace_document(filing)
    async with factory() as session:
        first = await fetch_primary_document(
            session, store, Archive(), filing, cik="0000320193", retrieved_at=K_KNOWN
        )
        again = await ingest_document(
            session,
            store,
            filing,
            HTML,
            filename="x.htm",
            source_url="https://www.sec.gov/x",
            retrieved_at=K_KNOWN + timedelta(days=1),
            declared_type="application/pdf",
        )
        await session.commit()
    assert first.created and first.parse_status == "PARSED" and first.chunks >= 4
    assert not again.created and again.document_id == first.document_id
    async with factory() as session:
        chunks = (await session.execute(select(FilingChunkRow))).scalars().all()
        found = await search_chunks(session, filing.filing_id, "revenue lower")
    text = " ".join(c.text for c in chunks)
    assert "alert" not in text and "<" not in text
    assert [c.section_path for c in found] == ["Item 7"]
    row = next(c for c in chunks if c.cells == ["Loss", "(1,234)"])
    assert row.cell_values == [None, "-1234"] and row.locator == "table 1 row 2"


def replace_document(filing: RegulatoryFiling) -> RegulatoryFiling:
    filing.primary_document = "report.htm"
    return filing


async def test_a_wrong_declared_type_is_flagged_and_unsafe_xml_rejected(
    factory: Factory,
    store: RawArtifactStore,  # noqa: F811
) -> None:
    await world(factory, store)
    filing = await _filing(factory, ACC_K)
    bomb = b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "yyyy">]><a>&x;</a>'
    async with factory() as session:
        flagged = await ingest_document(
            session,
            store,
            filing,
            b"%PDF-1.7 ...",
            filename="a.htm",
            source_url="https://www.sec.gov/a",
            retrieved_at=K_KNOWN,
            declared_type="text/html",
        )
        rejected = await ingest_document(
            session,
            store,
            filing,
            bomb,
            filename="b.xml",
            source_url="https://www.sec.gov/b",
            retrieved_at=K_KNOWN,
        )
        await session.commit()
        stored = await session.scalar(select(func.count()).select_from(FilingDocumentRow))
    assert flagged.mime_mismatch and flagged.parse_status == "UNPARSED"
    assert rejected.parse_status == "REJECTED" and rejected.chunks == 0
    assert stored == 2  # both originals are kept


async def test_statements_hold_the_filing_s_own_lines_and_rebuild_identically(
    factory: Factory,
    store: RawArtifactStore,  # noqa: F811
) -> None:
    await world(factory, store)
    filing = await _filing(factory, ACC_Q1)

    async def snapshot() -> list[tuple[str, str, str, str]]:
        async with factory() as session:
            await assemble_statements(session, filing.filing_id)
            await session.commit()
            rows = await session.execute(
                select(
                    FinancialStatementRow.statement_type,
                    StatementLineRow.canonical_metric,
                    StatementLineRow.source_concept,
                    StatementLineRow.value,
                )
                .join(StatementLineRow)
                .order_by(FinancialStatementRow.statement_type, StatementLineRow.ordinal)
            )
            return [(a, b, c, format(d.normalize(), "f")) for a, b, c, d in rows.all()]

    first = await snapshot()
    assert ("INCOME", "revenue", "us-gaap:Revenues", "100") in first
    assert await snapshot() == first


async def test_instance_facts_keep_their_taxonomy_version(
    factory: Factory,
    store: RawArtifactStore,  # noqa: F811
) -> None:
    issuer_id = await world(factory, store)
    facts, versions = parse_instance(INSTANCE, cik="320193", accession=ACC_Q1)
    assert versions == {"us-gaap": "2026"}
    async with factory() as session:
        assert await repository.insert_raw_facts(session, issuer_id, facts, raw_artifact_id=None)
        assert not await repository.insert_raw_facts(
            session, issuer_id, facts, raw_artifact_id=None
        )
        await session.commit()
        row = await session.get(RawFinancialFactRow, facts[0].source_fact_id)
    assert row is not None and row.taxonomy_version == "2026" and row.decimals == -6
    assert row.value_decimal == 0


async def test_an_amendment_is_linked_to_the_filing_it_restates(
    factory: Factory,
    store: RawArtifactStore,  # noqa: F811
) -> None:
    issuer_id = await world(factory, store)
    original = await _filing(factory, ACC_K)
    async with factory() as session:
        stored = await session.get(RegulatoryFiling, original.filing_id)
        assert stored is not None
        stored.report_period_end = original.report_period_end = date(2026, 12, 31)
        session.add(
            RegulatoryFiling(
                filing_id=uuid.uuid4(),
                issuer_id=issuer_id,
                source="SEC",
                source_filing_id="0000320193-27-000099",
                form_type="10-K/A",
                filed_date=original.filed_date + timedelta(days=30),
                first_observed_at=K_KNOWN + timedelta(days=30),
                report_period_end=original.report_period_end,
            )
        )
        await session.flush()
        assert await repository.link_amendments(session, issuer_id) == 1
        assert await repository.link_amendments(session, issuer_id) == 0
        await session.commit()
    amendment = await _filing(factory, "0000320193-27-000099")
    assert amendment.amendment_of == original.filing_id


async def test_the_diff_as_of_a_moment_cannot_see_a_later_filing(
    api: TestClient,  # noqa: F811
    factory: Factory,
    store: RawArtifactStore,  # noqa: F811
) -> None:
    await world(factory, store)
    q1, k = await _filing(factory, ACC_Q1), await _filing(factory, ACC_K)
    url = f"/api/v1/filings/{k.filing_id}/diff?against={q1.filing_id}"
    before = (K_KNOWN - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
    after = K_KNOWN.isoformat().replace("+00:00", "Z")
    with api:
        assert api.get(f"{url}&as_of={before}").status_code == 404
        seen = api.get(f"{url}&as_of={after}")
        latest = api.get(url)
    assert seen.status_code == latest.status_code == 200
    assert seen.json()["summary"] == latest.json()["summary"]
