"""Market-data read side: lineage choice, coverage honesty, latest freshness (M4.75-M4.77)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from tests.integration.conftest import Factory
from tests.unit.marketdata.test_canonical_models import MIN, T0, _trade, make_bar
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument, Venue
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.enums import (
    GapReason,
    MarketDataQuality,
    SessionKind,
    SessionPolicy,
)
from trading_platform.marketdata.freshness import DataFreshness
from trading_platform.marketdata.gaps import DetectedGap, continuous_expected_starts
from trading_platform.marketdata.ingest import IngestRequest, ingest_bars, series_key
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.policy import DeploymentMode, SourcePolicy
from trading_platform.marketdata.providers.resolver import MarketDataResolver, ResolverConfig
from trading_platform.marketdata.query_service import (
    InstrumentNotFoundError,
    MarketDataQueryService,
)

NOW = datetime(2026, 9, 21, 12, 0, tzinfo=UTC)
AAPL = uuid.UUID(int=1)  # make_bar's default instrument id
BTC = uuid.UUID(int=77)
END = T0 + 10 * MIN


async def _seed_instruments(factory: Factory) -> None:
    async with factory() as session:
        venue = Venue(
            mic="XNAS",
            name="NASDAQ",
            country_code="US",
            lifecycle_status="ACTIVE",
            source_id="t",
            source_observed_at=NOW,
        )
        session.add(venue)
        await session.flush()
        for instrument_id, kind, symbol, venue_id in (
            (AAPL, InstrumentType.EQUITY_COMMON, "AAPL", venue.venue_id),
            (BTC, InstrumentType.CRYPTO_SPOT_PAIR, "BTC-USD", None),
        ):
            session.add(
                Instrument(
                    instrument_id=instrument_id,
                    instrument_type=kind.value,
                    display_symbol=symbol,
                    display_name=symbol,
                    primary_venue_id=venue_id,
                    lifecycle_status=LifecycleStatus.ACTIVE.value,
                    classification_source="t",
                    classification_confidence=Decimal("1"),
                )
            )
        await session.commit()


def _service(session, root: Path, *, alpaca: bool = True, **enabled: bool):  # type: ignore[no-untyped-def]
    policy = SourcePolicy(enabled_overrides={"coinbase_exchange": True} | (enabled or {}))
    resolver = MarketDataResolver(policy, ResolverConfig(alpaca_configured=alpaca))
    return MarketDataQueryService(
        session,
        HistoricalBarStore(root),
        resolver,
        policy,
        deployment_mode=DeploymentMode.LOCAL_PERSONAL,
    )


def _minutes(indices: list[int], **kw: object) -> list:  # type: ignore[type-arg]
    return [make_bar(T0 + i * MIN, session_kind=SessionKind.REGULAR, **kw) for i in indices]


async def test_bars_come_from_one_resolved_lineage_with_honest_coverage(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed_instruments(factory)
    expected = continuous_expected_starts(T0, END, 60)
    key = series_key(make_bar())
    await ingest_bars(
        factory,
        HistoricalBarStore(tmp_path),
        _minutes([0, 1, 2, 5, 6, 7, 8, 9]),
        now=NOW,
        request=IngestRequest(
            window_start_ns=T0, window_end_ns=END, expected_starts={key: expected}
        ),
    )
    async with factory() as session:
        result = await _service(session, tmp_path).get_bars(
            AAPL, timeframe_seconds=60, start_ns=T0, end_ns=END
        )
    assert result.source is not None
    assert (result.source.provider_id, result.source.feed_id) == ("alpaca", "iex")
    assert result.source.quality is MarketDataQuality.FREE_EXCHANGE_LIMITED
    assert len(result.bars) == 8 and result.covered == [(T0, END)]
    assert [(g.start_ns, g.end_ns, g.reason) for g in result.gaps] == [
        (T0 + 3 * MIN, T0 + 5 * MIN, "UNKNOWN")
    ]
    assert result.complete is False  # covered, yet a known hole touches the range
    assert result.unavailable_reason is None and not result.truncated


async def test_a_range_inside_coverage_with_no_gap_is_complete_and_limits_truncate(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed_instruments(factory)
    await ingest_bars(factory, HistoricalBarStore(tmp_path), _minutes(list(range(10))), now=NOW)
    async with factory() as session:
        service = _service(session, tmp_path)
        full = await service.get_bars(AAPL, timeframe_seconds=60, start_ns=T0, end_ns=END)
        assert full.complete is True
        inner = await service.get_bars(
            AAPL, timeframe_seconds=60, start_ns=T0 + MIN, end_ns=T0 + 4 * MIN
        )
        assert inner.complete is True and len(inner.bars) == 3
        outside = await service.get_bars(
            AAPL, timeframe_seconds=60, start_ns=T0 - 5 * MIN, end_ns=END
        )
        assert outside.complete is False  # starts before anything was covered
        limited = await service.get_bars(
            AAPL, timeframe_seconds=60, start_ns=T0, end_ns=END, limit=4
        )
    assert len(limited.bars) == 4 and limited.truncated and limited.complete is False


async def test_session_policy_filters_and_reports_bars_it_cannot_classify(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed_instruments(factory)
    bars = [
        make_bar(T0, session_kind=SessionKind.REGULAR),
        make_bar(T0 + MIN, session_kind=SessionKind.PREMARKET),
        make_bar(T0 + 2 * MIN, session_kind=SessionKind.UNKNOWN),
    ]
    await ingest_bars(factory, HistoricalBarStore(tmp_path), bars, now=NOW)
    async with factory() as session:
        service = _service(session, tmp_path)
        regular = await service.get_bars(AAPL, timeframe_seconds=60, start_ns=T0, end_ns=END)
        extended = await service.get_bars(
            AAPL,
            timeframe_seconds=60,
            start_ns=T0,
            end_ns=END,
            session_policy=SessionPolicy.EXTENDED,
        )
        everything = await service.get_bars(
            AAPL,
            timeframe_seconds=60,
            start_ns=T0,
            end_ns=END,
            session_policy=SessionPolicy.ALL_PROVIDER,
        )
    assert [b.session_kind for b in regular.bars] == [SessionKind.REGULAR]
    assert regular.excluded_unknown_session == 1  # never silently treated as regular
    assert len(extended.bars) == 2 and len(everything.bars) == 3


async def test_no_stored_data_or_no_source_is_reported_not_substituted(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed_instruments(factory)
    async with factory() as session:
        nothing = await _service(session, tmp_path).get_bars(
            AAPL, timeframe_seconds=60, start_ns=T0, end_ns=END
        )
        assert nothing.source is None and "no 60s bars" in (nothing.unavailable_reason or "")
        unconfigured = await _service(session, tmp_path, alpaca=False).get_bars(
            AAPL, timeframe_seconds=60, start_ns=T0, end_ns=END
        )
        assert unconfigured.source is None and "not configured" in (
            unconfigured.unavailable_reason or ""
        )
        assert unconfigured.requested_provider == "alpaca" and unconfigured.bars == []
        try:
            await _service(session, tmp_path).get_bars(
                uuid.uuid4(), timeframe_seconds=60, start_ns=T0, end_ns=END
            )
        except InstrumentNotFoundError:
            pass
        else:
            raise AssertionError("an unknown instrument must raise")


async def test_data_of_another_provider_is_never_spliced_in(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed_instruments(factory)
    # only a Yahoo-style series is stored; alpaca (the resolved source) has nothing
    await ingest_bars(
        factory,
        HistoricalBarStore(tmp_path),
        [replace(b, provider_id="yahoo_yfinance", feed_id="yf") for b in _minutes([0, 1, 2])],
        now=NOW,
    )
    async with factory() as session:
        service = _service(session, tmp_path, yahoo_yfinance=True)
        default = await service.get_bars(AAPL, timeframe_seconds=60, start_ns=T0, end_ns=END)
        assert default.source is None and default.bars == []  # no silent substitution
        chosen = await service.get_bars(
            AAPL,
            timeframe_seconds=60,
            start_ns=T0,
            end_ns=END,
            provider_preference="yahoo_yfinance",
        )
        denied = await _service(session, tmp_path).get_bars(  # yahoo is disabled by default
            AAPL,
            timeframe_seconds=60,
            start_ns=T0,
            end_ns=END,
            provider_preference="yahoo_yfinance",
        )
    assert chosen.source is not None and chosen.source.provider_id == "yahoo_yfinance"
    assert chosen.source.quality is MarketDataQuality.UNOFFICIAL_PERSONAL  # labeled honestly
    assert chosen.quality_changed and chosen.fallback_reason == "explicit provider_preference"
    assert denied.source is None and "disabled" in (denied.unavailable_reason or "")


async def test_coverage_lists_every_series_and_only_open_gaps(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed_instruments(factory)
    await ingest_bars(factory, HistoricalBarStore(tmp_path), _minutes([0, 1]), now=NOW)
    async with factory() as session:
        await repo.record_gaps(
            session,
            [DetectedGap(T0 + 3 * MIN, T0 + 4 * MIN, 1, GapReason.WS_DISCONNECT)],
            instrument_id=AAPL,
            provider_id="alpaca",
            feed_id="iex",
            data_kind="bars",
            timeframe_seconds=60,
            detected_at=NOW,
        )
        await session.commit()
        report = await _service(session, tmp_path).get_coverage(AAPL)
    assert len(report.series) == 1 and report.series[0]["timeframe_seconds"] == 60
    assert [(g.reason, g.status) for g in report.open_gaps] == [("WS_DISCONNECT", "OPEN")]


async def test_latest_exposes_source_age_and_never_replaces_missing_with_zero(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed_instruments(factory)
    now_ns = int(NOW.timestamp()) * NS_PER_SECOND
    async with factory() as session:
        crypto_trade = replace(
            _trade(instrument_id=BTC, provider_id="coinbase_exchange", feed_id="ws"),
            event_time_ns=now_ns - 3 * NS_PER_SECOND,
            received_at_ns=now_ns - 2 * NS_PER_SECOND,
            normalized_at_ns=now_ns - 2 * NS_PER_SECOND,
        )
        await repo.upsert_latest_trade(session, crypto_trade)
        await session.commit()
        items = await _service(session, tmp_path).get_latest([BTC, AAPL], now_ns=now_ns)
    btc, aapl = items
    assert btc.source is not None and btc.source.provider_id == "coinbase_exchange"
    assert btc.trade is not None and btc.trade.price == Decimal("10.5")
    assert btc.quote is None and btc.bar is None  # absent means null, not zero
    assert btc.freshness is DataFreshness.LIVE and btc.age_seconds == 3.0
    # AAPL has a source but no value and no session calendar: UNKNOWN, with no fake age
    assert aapl.source is not None and aapl.trade is None
    assert aapl.freshness is DataFreshness.UNKNOWN and aapl.age_seconds is None


async def test_latest_batches_several_instruments_on_the_same_provider_without_crossing_rows(
    factory: Factory, tmp_path: Path
) -> None:
    """The DISTINCT ON batching (M4.144) must keep each instrument's own newest row separate —
    the risk a naive batch query could get wrong."""

    btc2, btc3 = uuid.uuid4(), uuid.uuid4()
    now_ns = int(NOW.timestamp()) * NS_PER_SECOND
    async with factory() as session:
        venue = None
        for instrument_id in (BTC, btc2, btc3):
            session.add(
                Instrument(
                    instrument_id=instrument_id,
                    instrument_type=InstrumentType.CRYPTO_SPOT_PAIR.value,
                    display_symbol=f"X{instrument_id.hex[:6]}-USD",
                    display_name="bench",
                    primary_venue_id=venue,
                    lifecycle_status=LifecycleStatus.ACTIVE.value,
                    classification_source="t",
                    classification_confidence=Decimal("1"),
                )
            )
        await session.commit()
    async with factory() as session:
        for instrument_id, price in ((BTC, "10.5"), (btc2, "999.25"), (btc3, "1.75")):
            await repo.upsert_latest_trade(
                session,
                replace(
                    _trade(
                        instrument_id=instrument_id,
                        provider_id="coinbase_exchange",
                        feed_id="ws",
                        price=Decimal(price),
                    ),
                    event_time_ns=now_ns - 3 * NS_PER_SECOND,
                    received_at_ns=now_ns - 2 * NS_PER_SECOND,
                    normalized_at_ns=now_ns - 2 * NS_PER_SECOND,
                ),
            )
        await session.commit()
        items = await _service(session, tmp_path).get_latest([BTC, btc2, btc3], now_ns=now_ns)
    by_id = {item.instrument_id: item for item in items}
    assert by_id[BTC].trade is not None and by_id[BTC].trade.price == Decimal("10.5")
    assert by_id[btc2].trade is not None and by_id[btc2].trade.price == Decimal("999.25")
    assert by_id[btc3].trade is not None and by_id[btc3].trade.price == Decimal("1.75")


async def test_latest_raises_for_the_first_missing_instrument_in_request_order(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed_instruments(factory)
    missing_first, missing_second = uuid.uuid4(), uuid.uuid4()
    async with factory() as session:
        service = _service(session, tmp_path)
        try:
            await service.get_latest([BTC, missing_first, AAPL, missing_second])
            raise AssertionError("expected InstrumentNotFoundError")
        except InstrumentNotFoundError as exc:
            assert str(missing_first) in str(exc) and str(missing_second) not in str(exc)


async def test_latest_loads_the_session_calendar_once_for_several_equities(
    factory: Factory, tmp_path: Path, monkeypatch
) -> None:
    aapl2 = uuid.uuid4()
    async with factory() as session:
        venue = Venue(
            mic="XNAS",
            name="NASDAQ",
            country_code="US",
            lifecycle_status="ACTIVE",
            source_id="t",
            source_observed_at=NOW,
        )
        session.add(venue)
        await session.flush()
        for instrument_id, symbol in ((AAPL, "AAPL"), (aapl2, "MSFT")):
            session.add(
                Instrument(
                    instrument_id=instrument_id,
                    instrument_type=InstrumentType.EQUITY_COMMON.value,
                    display_symbol=symbol,
                    display_name=symbol,
                    primary_venue_id=venue.venue_id,
                    lifecycle_status=LifecycleStatus.ACTIVE.value,
                    classification_source="t",
                    classification_confidence=Decimal("1"),
                )
            )
        await session.commit()

    calls = {"n": 0}
    real_load_calendar = repo.load_calendar

    async def counting_load_calendar(*args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        return await real_load_calendar(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(repo, "load_calendar", counting_load_calendar)
    async with factory() as session:
        items = await _service(session, tmp_path).get_latest([AAPL, aapl2])
    assert len(items) == 2 and calls["n"] == 1


# -- calendar persistence and its effect on freshness ------------------------------------------
async def test_sessions_are_stored_upserted_and_loaded_with_a_known_range(factory: Factory) -> None:
    import json
    from datetime import date

    from trading_platform.marketdata.calendar import US_EQUITY_GROUP, parse_alpaca_calendar

    def days(close: str) -> bytes:
        return json.dumps(
            [
                {
                    "date": "2026-11-27",
                    "open": "09:30",
                    "close": close,
                    "session_open": "0400",
                    "session_close": "2000",
                }
            ]
        ).encode()

    rows = parse_alpaca_calendar(days("16:00")).records
    async with factory() as session:
        assert (
            await repo.store_sessions(session, rows, source_id="alpaca_calendar", observed_at=NOW)
            == 3
        )
        # a corrected early close overwrites the same day instead of adding rows
        corrected = parse_alpaca_calendar(days("13:00")).records
        await repo.store_sessions(session, corrected, source_id="alpaca_calendar", observed_at=NOW)
        await session.commit()
        calendar = await repo.load_calendar(
            session, US_EQUITY_GROUP, date(2026, 11, 20), date(2026, 12, 1)
        )
    starts = calendar.expected_starts(
        int(datetime(2026, 11, 27, tzinfo=UTC).timestamp()) * NS_PER_SECOND,
        int(datetime(2026, 11, 28, tzinfo=UTC).timestamp()) * NS_PER_SECOND,
        60,
    )
    assert len(starts) == 210 and calendar.has_rows  # the 13:00 early close won
    empty = await _load_empty(factory)
    assert empty.has_rows is False


async def _load_empty(factory: Factory):  # type: ignore[no-untyped-def]
    from datetime import date

    from trading_platform.marketdata.calendar import US_EQUITY_GROUP

    async with factory() as session:
        return await repo.load_calendar(
            session, US_EQUITY_GROUP, date(2030, 1, 1), date(2030, 1, 5)
        )


async def test_latest_uses_the_stored_calendar_so_a_closed_weekend_is_not_an_outage(
    factory: Factory, tmp_path: Path
) -> None:
    import json

    from trading_platform.marketdata.calendar import parse_alpaca_calendar
    from trading_platform.marketdata.models import MarketBar  # noqa: F401

    await _seed_instruments(factory)
    friday_close = int(datetime(2026, 3, 6, 21, 0, tzinfo=UTC).timestamp()) * NS_PER_SECOND
    saturday = int(datetime(2026, 3, 7, 15, 0, tzinfo=UTC).timestamp()) * NS_PER_SECOND
    day = [
        {
            "date": "2026-03-06",
            "open": "09:30",
            "close": "16:00",
            "session_open": "0400",
            "session_close": "2000",
        }
    ]
    async with factory() as session:
        await repo.store_sessions(
            session,
            parse_alpaca_calendar(json.dumps(day).encode()).records,
            source_id="t",
            observed_at=NOW,
        )
        last_trade = replace(
            _trade(instrument_id=AAPL, provider_id="alpaca", feed_id="iex"),
            event_time_ns=friday_close - 20 * NS_PER_SECOND,
            received_at_ns=friday_close - 19 * NS_PER_SECOND,
            normalized_at_ns=friday_close - 19 * NS_PER_SECOND,
        )
        await repo.upsert_latest_trade(session, last_trade)
        await session.commit()
        (item,) = await _service(session, tmp_path).get_latest([AAPL], now_ns=saturday)
    assert item.trade is not None
    assert item.freshness is DataFreshness.NEAR_LIVE and "last session" in item.freshness_reason


# -- the calendar behind VWAP anchors (CLOSEOUT 06-04, M6.53) ----------------------------------
async def test_the_session_calendar_for_an_instrument_is_continuous_stored_or_absent(
    factory: Factory, tmp_path: Path
) -> None:
    import json
    from datetime import date

    from trading_platform.marketdata.calendar import ContinuousCalendar, parse_alpaca_calendar

    await _seed_instruments(factory)
    first = int(datetime(2026, 3, 6, 15, 0, tzinfo=UTC).timestamp()) * NS_PER_SECOND
    last = first + 3 * 3600 * NS_PER_SECOND
    day = [
        {
            "date": "2026-03-06",
            "open": "09:30",
            "close": "16:00",
            "session_open": "0400",
            "session_close": "2000",
        }
    ]
    async with factory() as session:
        service = _service(session, tmp_path)
        # no stored sessions yet: an equity has no calendar, it is not guessed from weekdays
        assert await service.session_calendar_for(AAPL, first, last) is None
        await repo.store_sessions(
            session,
            parse_alpaca_calendar(json.dumps(day).encode()).records,
            source_id="t",
            observed_at=NOW,
        )
        await session.commit()
        stored = await service.session_calendar_for(AAPL, first, last)
        assert stored is not None and not isinstance(stored, ContinuousCalendar)
        assert stored.session_date_at(first) == date(2026, 3, 6)
        # crypto never closes and needs no rows
        assert isinstance(await service.session_calendar_for(BTC, first, last), ContinuousCalendar)
        # a range far from every stored row finds none for an equity
        far = first + 400 * 86_400 * NS_PER_SECOND
        assert await service.session_calendar_for(AAPL, far, far + 3600 * NS_PER_SECOND) is None
        try:
            await service.session_calendar_for(uuid.UUID(int=999), first, last)
        except InstrumentNotFoundError:
            pass
        else:  # pragma: no cover
            raise AssertionError("an unknown instrument must be reported")


# -- backfill planning (M4.82) ------------------------------------------------------------------
async def test_a_backfill_plan_names_the_resolved_source_and_only_what_is_missing(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed_instruments(factory)
    await ingest_bars(
        factory,
        HistoricalBarStore(tmp_path),
        _minutes(list(range(5))),
        now=NOW,
        request=IngestRequest(window_start_ns=T0, window_end_ns=T0 + 5 * MIN),
    )
    async with factory() as session:
        plan = await _service(session, tmp_path).plan_backfill(
            AAPL,
            timeframe_seconds=60,
            start_ns=T0,
            end_ns=END,
            now_ns=int(NOW.timestamp()) * NS_PER_SECOND,
        )
    assert plan.source is not None and (plan.source.provider_id, plan.source.feed_id) == (
        "alpaca",
        "iex",
    )
    assert plan.request is not None and plan.missing == [
        (T0 + 5 * MIN, END)
    ]  # covered part skipped


async def test_a_backfill_plan_without_a_source_says_why_and_requests_nothing(
    factory: Factory, tmp_path: Path
) -> None:
    await _seed_instruments(factory)
    async with factory() as session:
        plan = await _service(session, tmp_path, alpaca=False).plan_backfill(
            AAPL, timeframe_seconds=60, start_ns=T0, end_ns=END, now_ns=T0
        )
    assert plan.request is None and plan.missing == [] and plan.unavailable_reason


async def test_a_backfill_plan_for_an_unknown_instrument_raises(
    factory: Factory, tmp_path: Path
) -> None:
    async with factory() as session:
        try:
            await _service(session, tmp_path).plan_backfill(
                uuid.uuid4(), timeframe_seconds=60, start_ns=T0, end_ns=END, now_ns=T0
            )
        except InstrumentNotFoundError:
            return
    raise AssertionError("expected InstrumentNotFoundError")
