"""Audit of candidate review, ticker reuse by an unrelated issuer, point-in-time lookup (M3
tests 042, 049, 050, 055) against a real PostgreSQL."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from tests.integration.conftest import Factory
from trading_platform.db.models.audit_event import AuditEvent
from trading_platform.instruments import candidates
from trading_platform.instruments.master_service import refresh_from_snapshot
from trading_platform.instruments.models import Instrument, InstrumentAlias
from trading_platform.instruments.resolution import ResolutionState, resolve_symbol
from trading_platform.instruments.sources.base import RawSnapshot, SnapshotStore
from trading_platform.instruments.sources.us_listed import NASDAQ_LISTED_SOURCE_ID

T0 = datetime(2026, 9, 21, 8, 0, tzinfo=UTC)
_COLUMNS = ["Symbol", "Security Name", "Market Category", "Test Issue"]
_COLUMNS += ["Financial Status", "Round Lot Size", "ETF", "NextShares"]
HEADER = "|".join(_COLUMNS) + "\n"


def _file(extra: list[tuple[str, str]], filler: int = 0) -> bytes:
    base = [(f"A{i:03d}", f"Company A{i} - Common Stock") for i in range(30)]
    base += extra + [(f"F{filler:03d}", f"Filler {filler} - Common Stock")]
    rows = "".join(f"{s}|{n}|Q|N|N|100|N|N\n" for s, n in base)
    return (HEADER + rows + "File Creation Time: 0910202623:00|||||||\n").encode()


async def _run(factory: Factory, tmp_path: Path, extra: list[tuple[str, str]], day: int):  # type: ignore[no-untyped-def]
    at = T0 + timedelta(days=day)
    snapshot = RawSnapshot(NASDAQ_LISTED_SOURCE_ID, "file:///n", _file(extra, day), at, "n.txt")
    return await refresh_from_snapshot(
        factory, SnapshotStore(tmp_path), NASDAQ_LISTED_SOURCE_ID, snapshot, now=at
    )


async def _audit_rows(factory: Factory) -> list[AuditEvent]:
    async with factory() as session:
        return list(
            (await session.execute(select(AuditEvent).where(AuditEvent.category == "instrument")))
            .scalars()
            .all()
        )


async def test_candidate_approval_and_rejection_write_audit_events(
    factory: Factory, tmp_path: Path
) -> None:
    await _run(factory, tmp_path, [("OLDX", "Acme Holdings Inc. Common Stock")], 0)
    await _run(factory, tmp_path, [("NEWX", "Acme Holdings Inc. Common Stock")], 1)
    async with factory() as session:
        pending = await candidates.list_candidates(session)
        assert len(pending) == 1
        await candidates.approve(session, pending[0].candidate_id, now=T0 + timedelta(days=2))
        await session.commit()

    rows = await _audit_rows(factory)
    assert [(r.operation, r.resource_type, r.outcome) for r in rows] == [
        ("candidate_approved", "reconciliation_candidate", "success")
    ]
    assert rows[0].metadata_["old_symbol"] == "OLDX"
    assert rows[0].metadata_["new_symbol"] == "NEWX"
    assert "survivor_instrument_id" in rows[0].metadata_

    # a second, independent candidate that is rejected stays traceable too
    await _run(factory, tmp_path, [("OLDY", "Zeta Group Inc. Common Stock")], 3)
    await _run(factory, tmp_path, [("NEWY", "Zeta Group Inc. Common Stock")], 4)
    async with factory() as session:
        pending = await candidates.list_candidates(session)
        await candidates.reject(session, pending[0].candidate_id, now=T0 + timedelta(days=5))
        await session.commit()
        rejected = await candidates.list_candidates(session, candidates.CandidateStatus.REJECTED)
    assert len(rejected) == 1 and rejected[0].reviewed_at is not None
    operations = sorted(r.operation for r in await _audit_rows(factory))
    assert operations == ["candidate_approved", "candidate_rejected"]


async def test_a_reused_ticker_by_an_unrelated_issuer_gets_a_new_uuid(
    factory: Factory, tmp_path: Path
) -> None:
    await _run(factory, tmp_path, [("REUSE", "Old Defunct Corp Common Stock")], 0)
    async with factory() as session:
        old = (
            await session.execute(select(Instrument).where(Instrument.display_symbol == "REUSE"))
        ).scalar_one()
        old.lifecycle_status = "DELISTED"  # confirmed delisted (a person's decision)
        await session.commit()
        old_id = old.instrument_id

    result = await _run(
        factory, tmp_path, [("REUSE", "Totally Different Holdings Common Stock")], 1
    )
    assert result.plan and result.plan["creates"] == 2  # REUSE + that day's filler row
    assert any("TICKER_REUSED_BY_DIFFERENT_NAME" in w for w in result.plan_warnings)

    async with factory() as session:
        instruments = (
            (await session.execute(select(Instrument).where(Instrument.display_symbol == "REUSE")))
            .scalars()
            .all()
        )
        assert len(instruments) == 2
        new = next(i for i in instruments if i.instrument_id != old_id)
        assert new.display_name == "Totally Different Holdings Common Stock"
        assert new.lifecycle_status == "ACTIVE"
        kept = await session.get(Instrument, old_id)
        assert kept is not None and kept.lifecycle_status == "DELISTED"  # history untouched
        old_alias = (
            await session.execute(
                select(InstrumentAlias).where(InstrumentAlias.instrument_id == old_id)
            )
        ).scalar_one()
        assert old_alias.alias_type == "FORMER_SYMBOL" and old_alias.valid_to is not None

    # importing the same data again does not create a third instrument
    await _run(factory, tmp_path, [("REUSE", "Totally Different Holdings Common Stock")], 2)
    async with factory() as session:
        count = len(
            (await session.execute(select(Instrument).where(Instrument.display_symbol == "REUSE")))
            .scalars()
            .all()
        )
    assert count == 2
    assert date(2026, 9, 22) == old_alias.valid_to  # the observed (import) date, not invented


async def test_point_in_time_lookup_returns_the_historical_symbol_owner(
    factory: Factory, tmp_path: Path
) -> None:
    await _run(factory, tmp_path, [("OLDX", "Acme Holdings Inc. Common Stock")], 0)
    await _run(factory, tmp_path, [("NEWX", "Acme Holdings Inc. Common Stock")], 1)
    approved_at = T0 + timedelta(days=2)
    async with factory() as session:
        pending = await candidates.list_candidates(session)
        survivor = await candidates.approve(session, pending[0].candidate_id, now=approved_at)
        await session.commit()
    from trading_platform.instruments.master_service import rebuild_index

    await rebuild_index(factory, now=approved_at)

    day_before = approved_at.date() - timedelta(days=1)
    async with factory() as session:
        # before the change OLDX was the instrument's symbol; NEWX did not exist yet
        old_then = await resolve_symbol(session, "OLDX", as_of=day_before)
        assert (old_then.state, old_then.instrument_id) == (ResolutionState.RESOLVED, survivor)
        new_then = await resolve_symbol(session, "NEWX", as_of=day_before)
        assert new_then.state is ResolutionState.NOT_FOUND
        # after the change the roles flip
        old_now = await resolve_symbol(session, "OLDX", as_of=approved_at.date())
        assert old_now.state is ResolutionState.NOT_FOUND
        new_now = await resolve_symbol(session, "NEWX", as_of=approved_at.date())
        assert (new_now.state, new_now.instrument_id) == (ResolutionState.RESOLVED, survivor)
        # today's (as_of=None) resolution: the former symbol is not a current identity
        assert (await resolve_symbol(session, "OLDX")).state is ResolutionState.NOT_FOUND
        assert (await resolve_symbol(session, "NEWX")).instrument_id == survivor


async def test_crypto_quote_assets_stay_distinct(factory: Factory) -> None:
    """BTC/USD and BTC/USDT are different instruments; one never resolves as the other (067)."""

    from trading_platform.instruments.models import InstrumentAlias as Alias
    from trading_platform.instruments.search import normalize_symbol_text, rebuild_search_index

    async with factory() as session:
        for symbol, name in (
            ("BTC-USD", "Bitcoin / U.S. Dollar"),
            ("BTC-USDT", "Bitcoin / Tether"),
        ):
            row = Instrument(
                instrument_type="CRYPTO_SPOT_PAIR",
                display_symbol=symbol,
                display_name=name,
                lifecycle_status="ACTIVE",
                classification_source="t",
                classification_confidence=1,
            )
            session.add(row)
            await session.flush()
            session.add(
                Alias(
                    instrument_id=row.instrument_id,
                    alias_type="LISTING_SYMBOL",
                    alias_value=symbol,
                    normalized_alias=normalize_symbol_text(symbol),
                    source_id="t",
                    is_primary=True,
                )
            )
        await session.flush()
        await rebuild_search_index(session, now=T0)
        await session.commit()
    async with factory() as session:
        usd = await resolve_symbol(session, "BTC/USD")
        usdt = await resolve_symbol(session, "btc_usdt")
        assert usd.state is ResolutionState.RESOLVED and usdt.state is ResolutionState.RESOLVED
        assert usd.instrument_id != usdt.instrument_id
        assert next(c.symbol for c in usd.candidates) == "BTC-USD"
        assert next(c.symbol for c in usdt.candidates) == "BTC-USDT"
