"""M8.104 KAP rows 61-85 over real PostgreSQL, against a fake of the MKK VYK API.

Every payload here is SYNTHETIC: it follows the field names of the published contract, but the
value formats (time, period, consolidation) are this project's assumptions, not observed responses.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.data_sources.providers.mkk.models import DisclosureDetail, DisclosureInfo
from trading_platform.data_sources.raw_model import ProviderSchemaDrift
from trading_platform.fundamentals.ingestion.kap import ingest_disclosure, ingest_from
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.fundamentals.models import (
    CompanyEventRow,
    FilingChunkRow,
    FilingDocumentRow,
    RawArtifactRow,
    RegulatoryFiling,
)
from trading_platform.fundamentals.sources.kap.parser import (
    KapContractError,
    event_type,
    parse_disclosure,
    published_time,
)
from trading_platform.instruments.models import IssuerIdentifier

SEEN = datetime(2026, 8, 20, 9, 0, tzinfo=UTC)
PDF = b"%PDF-1.7 synthetic"


def detail(index: str = "1200001", **changes: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "disclosureIndex": index,
        "senderId": "member-1",
        "senderTitle": "Örnek Sanayi A.Ş.",
        "senderExchCodes": ["ornek"],
        "disclosureType": "FR",
        "disclosureClass": "FR",
        "subject": {"tr": "Finansal Rapor", "en": "Financial Report"},
        "summary": {"tr": "Yıllık sonuçlar açıklandı", "en": "Results announced"},
        "consolidation": "Konsolide",
        "year": "2026",
        "period": {"tr": "6 Aylık", "en": "6 Months"},
        "time": "19.08.2026 18:30:05",
        "relatedStocks": [{"code": "ORNEK"}],
        "htmlMessages": [{"id": "1", "tr": "<p>Hasılat arttı.</p>", "en": "<p>Revenue rose.</p>"}],
        "attachmentUrls": [
            {
                "url": "https://apigwdev.mkk.com.tr/api/vyk/downloadAttachment/att-1",
                "fileName": "rapor.pdf",
            },
            {"url": "https://elsewhere.example/steal", "fileName": "x.pdf"},
        ],
    }
    body.update(changes)
    return body


class FakeMkk:
    def __init__(self, *details: dict[str, Any]) -> None:
        self.details = {d["disclosureIndex"]: d for d in details}
        self.fetched: list[str] = []
        self.downloaded: list[str] = []

    def disclosures(self, disclosure_index: str) -> list[DisclosureInfo]:
        return [
            DisclosureInfo(disclosureIndex=i)
            for i in sorted(self.details)
            if int(i) >= int(disclosure_index)
        ]

    def disclosure_detail_raw(
        self, disclosure_index: str, *, file_type: str = "data"
    ) -> tuple[bytes, DisclosureDetail]:
        self.fetched.append(disclosure_index)
        body = self.details[disclosure_index]
        try:
            model = DisclosureDetail.model_validate(body)
        except ValueError as exc:
            raise ProviderSchemaDrift("mkk", "disclosureDetail", exc) from None  # type: ignore[arg-type]
        return json.dumps(body, ensure_ascii=False).encode(), model

    def download_attachment(self, attachment_id: str) -> bytes:
        self.downloaded.append(attachment_id)
        return PDF


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


async def _ingest(factory: Factory, store: RawArtifactStore, api: FakeMkk, index: str) -> Any:
    async with factory() as session:
        result = await ingest_disclosure(session, store, api, index, retrieved_at=SEEN)
        await session.commit()
        return result


async def _count(factory: Factory, model: type) -> int:
    async with factory() as session:
        return await session.scalar(select(func.count()).select_from(model)) or 0


# -- parsing (rows 61-75, 78-79, 82-83) ------------------------------------------------------
def test_the_disclosure_is_parsed_with_both_languages_kept_apart() -> None:
    item = parse_disclosure(DisclosureDetail.model_validate(detail()))
    assert (item.disclosure_id, item.member_id) == ("1200001", "member-1")
    assert item.source_url == "https://www.kap.org.tr/tr/Bildirim/1200001"
    assert item.published_at.isoformat() == "2026-08-19T18:30:05+03:00"
    assert item.subject == {"tr": "Finansal Rapor", "en": "Financial Report"}
    assert item.summary["tr"] == "Yıllık sonuçlar açıklandı"
    assert item.languages == ("tr", "en") and item.stock_codes == ("ORNEK",)
    assert item.is_financial_report and item.event_type == "FINANCIAL_REPORT"
    assert item.consolidation_scope == "CONSOLIDATED" and item.year == 2026
    assert (item.period_label, item.period_semantics) == ("6 Aylık", "YTD_2Q")
    assert [a.attachment_id for a in item.attachments] == ["att-1", None]


@pytest.mark.parametrize(
    ("label", "semantics"),
    [("3 Aylık", "QUARTER_ONLY"), ("9 Aylık", "YTD_3Q"), ("Yıllık", "ANNUAL"), ("??", None)],
)
def test_periods_keep_the_source_label(label: str, semantics: str | None) -> None:
    item = parse_disclosure(DisclosureDetail.model_validate(detail(period={"tr": label})))
    assert (item.period_label, item.period_semantics) == (label, semantics)


@pytest.mark.parametrize(
    ("label", "scope"),
    [
        ("Konsolide Olmayan", "UNCONSOLIDATED"),
        ("Unconsolidated", "UNCONSOLIDATED"),
        ("Consolidated", "CONSOLIDATED"),
        ("Belirsiz", "UNKNOWN"),
        (None, "UNKNOWN"),
    ],
)
def test_consolidation_is_never_guessed(label: str | None, scope: str) -> None:
    item = parse_disclosure(DisclosureDetail.model_validate(detail(consolidation=label)))
    assert item.consolidation_scope == scope and item.consolidation_label == label


@pytest.mark.parametrize(
    ("subject", "expected"),
    [
        ("Kar Payı Dağıtımı", "DIVIDEND"),
        ("Sermaye Artırımı", "CAPITAL_INCREASE"),
        ("Sermaye Azaltımı", "CAPITAL_DECREASE"),
        ("Genel Kurul Toplantısı", "GENERAL_MEETING"),
        ("Birleşme İşlemleri", "MERGER"),
        ("Pay Alım Teklifi", "TAKEOVER"),
        ("Devre Kesici", "CIRCUIT_BREAKER"),
        ("Yeni İş İlişkisi", "MATERIAL_EVENT"),
    ],
)
def test_corporate_actions_map_to_event_types(subject: str, expected: str) -> None:
    assert event_type("ODA", "ODA", subject) == expected


@pytest.mark.parametrize(
    "value", [None, "", "yesterday", "2026-08-19T18:30:05", "31.02.2026 10:00"]
)
def test_an_unreadable_publication_time_fails_loudly(value: str | None) -> None:
    with pytest.raises(KapContractError):
        published_time(value)


# -- storage (rows 76-78, 80-81, 84-85) ------------------------------------------------------
async def test_ingestion_stores_everything_once(factory: Factory, store: RawArtifactStore) -> None:
    api = FakeMkk(detail())
    first = await _ingest(factory, store, api, "1200001")
    again = await _ingest(factory, store, api, "1200001")
    assert first.created and not again.created and first.filing_id == again.filing_id
    assert (
        first.skipped_attachments == 1 and api.downloaded[0] == "att-1"
    )  # the other never fetched
    assert await _count(factory, RegulatoryFiling) == 1
    assert await _count(factory, CompanyEventRow) == 1
    assert await _count(factory, FilingDocumentRow) == 3  # Turkish, English, the PDF
    async with factory() as session:
        documents = (await session.execute(select(FilingDocumentRow))).scalars().all()
        pdf = next(d for d in documents if d.filename == "rapor.pdf")
        texts = (await session.execute(select(FilingChunkRow.text))).scalars().all()
        member = await session.scalar(select(IssuerIdentifier.id_value))
        event = await session.scalar(select(CompanyEventRow))
    assert pdf.sha256 == hashlib.sha256(PDF).hexdigest() and pdf.parse_status == "UNPARSED"
    assert sorted(d.language for d in documents if d.language) == ["en", "tr"]
    assert sorted(texts) == ["Hasılat arttı.", "Revenue rose."] and member == "member-1"
    assert event is not None and event.title == "Finansal Rapor"
    assert event.payload is not None and event.payload["subject"]["en"] == "Financial Report"


async def test_a_disclosure_without_attachments_or_bodies(
    factory: Factory, store: RawArtifactStore
) -> None:
    api = FakeMkk(detail(attachmentUrls=None, htmlMessages=None))
    result = await _ingest(factory, store, api, "1200001")
    assert result.documents == 0 and result.skipped_attachments == 0


async def test_a_correction_is_linked_and_the_original_kept(
    factory: Factory, store: RawArtifactStore
) -> None:
    api = FakeMkk(
        detail(),
        detail("1200002", relatedDisclosureIndex="1200001", time="20.08.2026 10:00"),
    )
    async with factory() as session:
        results = await ingest_from(session, store, api, "1", retrieved_at=SEEN)
        await session.commit()
        assert await ingest_from(session, store, api, "1", retrieved_at=SEEN) == []
        rows = (await session.execute(select(RegulatoryFiling))).scalars().all()
    assert len(results) == 2 and len(rows) == 2
    by_id = {r.source_filing_id: r for r in rows}
    assert by_id["1200002"].amendment_of == by_id["1200001"].filing_id


async def test_a_changed_contract_keeps_the_bytes_and_stops(
    factory: Factory, store: RawArtifactStore
) -> None:
    api = FakeMkk(detail(time="next Tuesday"))
    async with factory() as session:
        with pytest.raises(KapContractError):
            await ingest_disclosure(session, store, api, "1200001", retrieved_at=SEEN)
        await session.commit()
        status = await session.scalar(select(RawArtifactRow.parser_status))
    assert status == "FAILED" and await _count(factory, RegulatoryFiling) == 0
    with pytest.raises(ProviderSchemaDrift):
        FakeMkk(detail(surprise="field")).disclosure_detail_raw("1200001")


async def test_kap_and_sec_events_live_side_by_side(
    factory: Factory, store: RawArtifactStore
) -> None:
    await _ingest(factory, store, FakeMkk(detail()), "1200001")
    async with factory() as session:
        issuer = await session.scalar(select(CompanyEventRow.issuer_id))
        session.add(
            CompanyEventRow(
                event_id=__import__("uuid").uuid4(),
                issuer_id=issuer,
                source="SEC",
                source_event_id="1200001",  # the same id in another source is another event
                event_type="REGULATORY_FILING",
                observed_at=SEEN + timedelta(days=1),
                source_url="https://www.sec.gov/x",
            )
        )
        await session.commit()
    assert await _count(factory, CompanyEventRow) == 2
