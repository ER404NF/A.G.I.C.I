"""KAP manual snapshot through the real pipeline: import -> gates -> reconcile -> search."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.instruments.master_service import refresh_from_snapshot
from trading_platform.instruments.models import Instrument, InstrumentAlias, SourceSnapshot, Venue
from trading_platform.instruments.resolution import ResolutionState, resolve_symbol
from trading_platform.instruments.search import InstrumentSearchService, SearchFilters
from trading_platform.instruments.sources.base import RawSnapshot, SnapshotStore
from trading_platform.instruments.sources.us_listed import KAP_SOURCE_ID

FIXTURES = Path(__file__).parent.parent / "unit" / "instruments" / "fixtures"
T0 = datetime(2026, 9, 21, 8, 0, tzinfo=UTC)


def _snap(content: bytes, at: datetime = T0, name: str = "kap.csv") -> RawSnapshot:
    return RawSnapshot(KAP_SOURCE_ID, "file:///kap", content, at, name)


async def _refresh(factory: Factory, tmp_path: Path, content: bytes, at: datetime = T0, **kw):  # type: ignore[no-untyped-def]
    return await refresh_from_snapshot(
        factory, SnapshotStore(tmp_path), KAP_SOURCE_ID, _snap(content, at), now=at, **kw
    )


def _companies(count: int) -> bytes:
    rows = "".join(f"ABC{i:03d},Örnek Şirket {i} A.Ş.,ANKARA,\n" for i in range(count))
    return f"code,company_name,province,audit_company\n{rows}".encode()


async def test_csv_import_creates_bist_instruments_with_a_turkish_venue(
    factory: Factory, tmp_path: Path
) -> None:
    result = await _refresh(factory, tmp_path, (FIXTURES / "kap_companies.csv").read_bytes())
    assert result.outcome == "STAGED" and result.applied
    assert result.plan and result.plan["creates"] == 4
    async with factory() as session:
        venue = (await session.execute(select(Venue))).scalar_one()
        instruments = (await session.execute(select(Instrument))).scalars().all()
    assert (venue.mic, venue.country_code, venue.name) == ("XIST", "TR", "Borsa Istanbul")
    assert {i.display_symbol for i in instruments} == {"ASELX", "SISEX", "TURKX", "KOCEX"}
    sise = next(i for i in instruments if i.display_symbol == "SISEX")
    assert sise.display_name == "ŞİŞE VE CAM Örnek FABRİKALARI A.Ş."  # stored exactly
    assert sise.classification_source == "kap_company_directory"
    assert float(sise.classification_confidence) == 0.7


async def test_saved_html_page_with_too_many_bad_rows_is_rejected(
    factory: Factory, tmp_path: Path
) -> None:
    result = await refresh_from_snapshot(
        factory,
        SnapshotStore(tmp_path),
        KAP_SOURCE_ID,
        _snap((FIXTURES / "kap_companies.html").read_bytes(), name="kap.html"),
        now=T0,
    )
    # 1 of 5 rows is invalid (lower-case code) = 20% > 5%: the gate refuses it, by design
    assert result.outcome == "REJECTED" and "UNPARSABLE_ROWS" in (result.anomalies or "")
    async with factory() as session:
        assert (
            await session.execute(select(func.count()).select_from(Instrument))
        ).scalar_one() == 0
        row = (await session.execute(select(SourceSnapshot))).scalar_one()
    assert row.ingest_status == "REJECTED"  # raw evidence kept, nothing reconciled


async def test_turkish_search_and_resolution_over_imported_companies(
    factory: Factory, tmp_path: Path
) -> None:
    await _refresh(factory, tmp_path, (FIXTURES / "kap_companies.csv").read_bytes())
    async with factory() as session:
        service = InstrumentSearchService(session)
        # ASCII-typed queries find Turkish names (and dotted/dotless I variants)
        for query in (
            "sise",
            "ŞİŞE",
            "sise ve cam",
            "turk ornek hava",
            "TÜRK ÖRNEK",
            "koc ornek holding",
        ):
            hits = await service.search(query, SearchFilters())
            assert hits, query
        assert (await service.search("sise", SearchFilters()))[0].primary_symbol == "SISEX"
        only_tr = await service.search("a", SearchFilters(country="TR"), 20)
        assert all(h.country_code == "TR" for h in only_tr)
        resolved = await resolve_symbol(session, "sisex", market_mic="XIST")
        assert resolved.state is ResolutionState.RESOLVED


async def test_a_count_collapse_is_rejected_and_reconciles_nothing(
    factory: Factory, tmp_path: Path
) -> None:
    await _refresh(factory, tmp_path, _companies(100))
    collapsed = await _refresh(factory, tmp_path, _companies(40), T0 + timedelta(days=7))
    assert collapsed.outcome == "REJECTED" and "RECORD_COUNT_DROP" in (collapsed.anomalies or "")
    async with factory() as session:
        assert (
            await session.execute(select(func.count()).select_from(Instrument))
        ).scalar_one() == 100


async def test_a_new_code_for_the_same_company_becomes_a_symbol_change_candidate(
    factory: Factory, tmp_path: Path
) -> None:
    base = _companies(30) + "OLDCO,Eski Örnek Holding A.Ş.,İSTANBUL,\n".encode()
    await _refresh(factory, tmp_path, base)
    renamed = _companies(30) + "NEWCO,Eski Örnek Holding A.Ş.,İSTANBUL,\n".encode()
    second = await _refresh(factory, tmp_path, renamed, T0 + timedelta(days=7))
    assert second.plan and second.plan["candidates"] == 1  # reviewed by a person, never auto-merged
    async with factory() as session:
        aliases = (
            (
                await session.execute(
                    select(InstrumentAlias.alias_value).where(
                        InstrumentAlias.alias_type == "LISTING_SYMBOL"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert "OLDCO" in aliases and "NEWCO" in aliases


async def test_a_clean_saved_html_page_imports_like_the_csv(
    factory: Factory, tmp_path: Path
) -> None:
    rows = "".join(
        f"<tr><td>ABC{i:03d}</td><td>Örnek Şirket {i} A.Ş.</td><td>ANKARA</td><td></td></tr>"
        for i in range(25)
    )
    page = (
        "<html><body><table><tr><th>Code</th><th>Company Name</th><th>Province</th>"
        f"<th>Independent Audit Company</th></tr>{rows}</table></body></html>"
    ).encode()
    result = await refresh_from_snapshot(
        factory,
        SnapshotStore(tmp_path),
        KAP_SOURCE_ID,
        _snap(page, name="kap.html"),
        now=T0,
    )
    assert result.outcome == "STAGED" and result.applied and result.plan
    assert result.plan["creates"] == 25
