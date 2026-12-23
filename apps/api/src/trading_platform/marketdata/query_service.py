"""Read side of market data for the API (M4.75-M4.77, M4.109, M4.110, M4.113).

Rules the responses follow:

* ONE returned series is ONE provider/feed lineage. The source is chosen by the deterministic
  resolver (or an explicit ``provider_preference`` that the source policy allows); it is never
  spliced from several providers and never silently replaced. If the resolved source has no
  stored data the answer says so: ``source`` is null with a reason and ``bars`` is empty.
* coverage is reported next to the bars but is NOT completeness: ``complete`` is true only when
  the requested range lies inside one covered interval AND no open gap touches it.
* a missing value is ``None`` (JSON null), never ``0``; the age of the last value is always
  exposed instead of hiding it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.instruments.enums import InstrumentType
from trading_platform.instruments.models import Instrument, Venue
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.backfill import (
    BackfillRequest,
    Interval,
    clamp_to_provider,
    plan_missing,
)
from trading_platform.marketdata.calendar import (
    US_EQUITY_GROUP,
    ContinuousCalendar,
    SessionCalendar,
)
from trading_platform.marketdata.db_models import (
    LatestMarketBar,
    LatestMarketQuote,
    LatestMarketTrade,
    MarketDataCoverage,
    MarketDataGap,
)
from trading_platform.marketdata.enums import (
    AdjustmentMode,
    MarketDataQuality,
    SessionKind,
    SessionPolicy,
)
from trading_platform.marketdata.freshness import (
    ConnectionState,
    DataFreshness,
    FreshnessInput,
    MarketState,
    compute_freshness,
)
from trading_platform.marketdata.fx_history import TIMEFRAMES as FX_TIMEFRAMES
from trading_platform.marketdata.fx_history import FxHistory, Notice
from trading_platform.marketdata.manual_import import PROVIDER_ID as IMPORT_PROVIDER_ID
from trading_platform.marketdata.models import MarketBar
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.limits import SOURCE_LIMITS
from trading_platform.marketdata.providers.policy import (
    DeploymentMode,
    MarketDataPurpose,
    PolicyDeniedError,
    SourcePolicy,
)
from trading_platform.marketdata.providers.resolver import (
    BIST_MIC,
    US_MICS,
    DataKind,
    InstrumentContext,
    MarketDataResolver,
)
from trading_platform.marketdata.session_memory import (
    CHART_ONLY,
    MEMORY_ONLY_PROVIDERS,
    NO_DOWNLOAD,
    SessionMemory,
)

DEFAULT_LIMIT = 5000
MAX_LIMIT = 20000

_SESSION_FILTERS: dict[SessionPolicy, frozenset[SessionKind]] = {
    SessionPolicy.REGULAR_ONLY: frozenset({SessionKind.REGULAR, SessionKind.CONTINUOUS_24_7}),
    SessionPolicy.EXTENDED: frozenset(
        {
            SessionKind.REGULAR,
            SessionKind.PREMARKET,
            SessionKind.AFTERMARKET,
            SessionKind.CONTINUOUS_24_7,
        }
    ),
    SessionPolicy.CONTINUOUS: frozenset({SessionKind.CONTINUOUS_24_7}),
    SessionPolicy.REFERENCE_DAILY: frozenset({SessionKind.DAILY_REFERENCE}),
}


class InstrumentNotFoundError(LookupError):
    pass


@dataclass(frozen=True)
class SourceInfo:
    provider_id: str
    feed_id: str
    quality: MarketDataQuality


@dataclass(frozen=True)
class GapInfo:
    start_ns: int
    end_ns: int
    reason: str
    status: str


@dataclass
class BarsResult:
    instrument_id: uuid.UUID
    timeframe_seconds: int
    source: SourceInfo | None
    bars: list[MarketBar] = field(default_factory=list)
    unavailable_reason: str | None = None
    notice: Notice | None = None
    requested_provider: str | None = None
    fallback_reason: str | None = None
    quality_changed: bool = False
    complete: bool = False
    covered: list[tuple[int, int]] = field(default_factory=list)
    gaps: list[GapInfo] = field(default_factory=list)
    truncated: bool = False
    excluded_unknown_session: int = 0


@dataclass
class LatestItem:
    instrument_id: uuid.UUID
    source: SourceInfo | None
    quote: LatestMarketQuote | None = None
    trade: LatestMarketTrade | None = None
    bar: LatestMarketBar | None = None
    freshness: DataFreshness = DataFreshness.UNKNOWN
    age_seconds: float | None = None
    freshness_reason: str = "no value has been received"
    unavailable_reason: str | None = None


@dataclass
class BackfillPlan:
    """What a backfill request would do. ``request`` is None when nothing can be requested."""

    request: BackfillRequest | None = None
    source: SourceInfo | None = None
    missing: list[Interval] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    unavailable_reason: str | None = None


@dataclass
class CoverageReport:
    instrument_id: uuid.UUID
    series: list[dict[str, object]] = field(default_factory=list)
    open_gaps: list[GapInfo] = field(default_factory=list)


def _latest_from_memory(
    memory: SessionMemory, instrument_id: uuid.UUID
) -> tuple[LatestMarketQuote | None, None, LatestMarketBar | None]:
    """In the shape of the stored rows, but never added to a session."""

    quote, bar = memory.quote(instrument_id), memory.last_bar(instrument_id)
    return (
        LatestMarketQuote(
            instrument_id=instrument_id,
            provider_id=quote.provider_id,
            feed_id=quote.feed_id,
            bid_price=quote.bid_price,
            bid_size=quote.bid_size,
            ask_price=quote.ask_price,
            ask_size=quote.ask_size,
            event_time_ns=quote.event_time_ns,
            received_at_ns=quote.received_at_ns,
            quality=quote.quality.value,
        )
        if quote is not None
        else None,
        None,
        LatestMarketBar(
            instrument_id=instrument_id,
            provider_id=bar.provider_id,
            feed_id=bar.feed_id,
            timeframe_seconds=bar.timeframe_seconds,
            bar_start_ns=bar.bar_start_ns,
            bar_end_ns=bar.bar_end_ns,
            open=bar.open,
            high=bar.high,
            low=bar.low,
            close=bar.close,
            volume=bar.volume,
            revision=bar.revision,
            settlement_state=bar.settlement_state.value,
            last_observed_at_ns=bar.last_observed_at_ns,
            quality=bar.quality.value,
        )
        if bar is not None
        else None,
    )


class MarketDataQueryService:
    def __init__(
        self,
        session: AsyncSession,
        store: HistoricalBarStore,
        resolver: MarketDataResolver,
        policy: SourcePolicy,
        *,
        deployment_mode: DeploymentMode = DeploymentMode.LOCAL_PERSONAL,
        fx: FxHistory | None = None,
    ) -> None:
        # given only to the chart: without it, data that may not be kept is refused
        self._fx = fx
        self._memory: SessionMemory | None = fx.memory if fx is not None else None
        self._session = session
        self._store = store
        self._resolver = resolver
        self._policy = policy
        self._mode = deployment_mode

    # -- helpers -----------------------------------------------------------------------------
    async def _context(self, instrument_id: uuid.UUID) -> InstrumentContext:
        instrument = await self._session.get(Instrument, instrument_id)
        if instrument is None:
            raise InstrumentNotFoundError(str(instrument_id))
        venue = (
            await self._session.get(Venue, instrument.primary_venue_id)
            if instrument.primary_venue_id
            else None
        )
        return InstrumentContext(
            InstrumentType(instrument.instrument_type),
            venue.mic if venue else None,
            venue.country_code if venue else None,
        )

    async def _lineage(
        self,
        instrument_id: uuid.UUID,
        context: InstrumentContext,
        purpose: MarketDataPurpose,
        preference: str | None,
    ) -> tuple[str | None, str | None, MarketDataQuality | None, dict[str, object]]:
        """(provider, feed, quality, decision facts) or (None, ..., reason)."""

        imported = await self._imported_bist_quality(instrument_id, context)
        decision = self._resolver.resolve(
            context,
            data_kind=DataKind.BARS,
            purpose=purpose,
            deployment_mode=self._mode,
            official_bist_coverage=None if imported is None else imported is not False,
        )
        facts: dict[str, object] = {
            "requested_provider": decision.requested_provider,
            "fallback_reason": decision.fallback_reason,
            "quality_changed": decision.quality_changed,
        }
        provider, feed, quality = decision.provider_id, decision.feed_id, decision.quality
        if provider == IMPORT_PROVIDER_ID and isinstance(imported, MarketDataQuality):
            # an import is labelled by what was DECLARED when it was stored (MANUAL_IMPORTED unless
            # the person said it is the exchange's own data), never by the policy's best case
            quality = imported
        if preference and preference != provider:
            try:
                rule = self._policy.assert_allowed(
                    provider_id=preference, purpose=purpose, deployment_mode=self._mode
                )
            except PolicyDeniedError as exc:
                return None, None, None, {**facts, "reason": exc.reason}
            provider, feed, quality = preference, None, rule.quality
            facts.update(
                requested_provider=preference,
                fallback_reason="explicit provider_preference",
                quality_changed=rule.quality is not decision.quality,
            )
        if provider is None:
            return None, None, None, {**facts, "reason": decision.reason}
        return provider, feed, quality, facts

    async def _imported_bist_quality(
        self, instrument_id: uuid.UUID, context: InstrumentContext
    ) -> MarketDataQuality | bool | None:
        """For a Borsa Istanbul instrument: the quality its imported bars were stored with, or
        False when none are stored (CLOSEOUT 04-10). None for any other instrument."""

        if context.market_mic != BIST_MIC:
            return None
        found = (
            await self._session.execute(
                select(MarketDataCoverage.quality)
                .where(
                    MarketDataCoverage.instrument_id == instrument_id,
                    MarketDataCoverage.provider_id == IMPORT_PROVIDER_ID,
                    MarketDataCoverage.data_kind == "bars",
                    MarketDataCoverage.adjustment_mode == AdjustmentMode.RAW.value,
                )
                .order_by(MarketDataCoverage.quality)
                .limit(1)
            )
        ).scalar_one_or_none()
        return MarketDataQuality(found) if found is not None else False

    async def _stored_feed(
        self, instrument_id: uuid.UUID, provider: str, timeframe: int, wanted: str | None
    ) -> str | None:
        feeds = (
            (
                await self._session.execute(
                    select(MarketDataCoverage.feed_id)
                    .where(
                        MarketDataCoverage.instrument_id == instrument_id,
                        MarketDataCoverage.provider_id == provider,
                        MarketDataCoverage.data_kind == "bars",
                        MarketDataCoverage.timeframe_seconds == timeframe,
                        MarketDataCoverage.adjustment_mode == AdjustmentMode.RAW.value,
                    )
                    .distinct()
                )
            )
            .scalars()
            .all()
        )
        if not feeds:
            return None
        if wanted in feeds:
            return wanted
        return sorted(feeds)[0]  # one lineage, chosen deterministically

    # -- bars --------------------------------------------------------------------------------
    async def get_bars(
        self,
        instrument_id: uuid.UUID,
        *,
        timeframe_seconds: int,
        start_ns: int,
        end_ns: int,
        session_policy: SessionPolicy = SessionPolicy.REGULAR_ONLY,
        provider_preference: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> BarsResult:
        context = await self._context(instrument_id)
        result = BarsResult(instrument_id, timeframe_seconds, None)
        provider, feed, quality, facts = await self._lineage(
            instrument_id, context, MarketDataPurpose.CHART, provider_preference
        )
        result.requested_provider = facts.get("requested_provider")  # type: ignore[assignment]
        result.fallback_reason = facts.get("fallback_reason")  # type: ignore[assignment]
        result.quality_changed = bool(facts.get("quality_changed"))
        if provider is None or quality is None:
            result.unavailable_reason = str(facts.get("reason") or "no source is available")
            return result
        if provider in MEMORY_ONLY_PROVIDERS:
            return await self._bars_from_memory(
                result, SourceInfo(provider, feed or "", quality), start_ns, end_ns, limit
            )

        stored_feed = await self._stored_feed(instrument_id, provider, timeframe_seconds, feed)
        if stored_feed is None:
            result.unavailable_reason = (
                f"no {timeframe_seconds}s bars from {provider} are stored for this instrument yet"
            )
            return result
        result.source = SourceInfo(provider, stored_feed, quality)

        stored = self._store.read_bars(
            provider_id=provider,
            feed_id=stored_feed,
            timeframe_seconds=timeframe_seconds,
            instrument_id=instrument_id,
            start_ns=start_ns,
            end_ns=end_ns,
        )
        allowed = _SESSION_FILTERS.get(session_policy)
        if allowed is None:  # ALL_PROVIDER
            bars = stored
        else:
            bars = [b for b in stored if b.session_kind in allowed]
            result.excluded_unknown_session = sum(
                1 for b in stored if b.session_kind is SessionKind.UNKNOWN
            )
        limit = max(1, min(limit, MAX_LIMIT))
        if len(bars) > limit:
            bars, result.truncated = bars[:limit], True
        result.bars = bars

        result.covered = await repo.coverage_intervals(
            self._session,
            instrument_id=instrument_id,
            provider_id=provider,
            feed_id=stored_feed,
            data_kind="bars",
            timeframe_seconds=timeframe_seconds,
            adjustment_mode=AdjustmentMode.RAW.value,
        )
        gaps = await self._gaps(instrument_id, provider, stored_feed, timeframe_seconds)
        result.gaps = [g for g in gaps if g.start_ns < end_ns and start_ns < g.end_ns]
        result.complete = (
            not result.truncated
            and not result.gaps
            and any(lo <= start_ns and end_ns <= hi for lo, hi in result.covered)
        )
        return result

    async def _bars_from_memory(
        self, result: BarsResult, source: SourceInfo, start_ns: int, end_ns: int, limit: int
    ) -> BarsResult:
        if self._fx is None:
            result.unavailable_reason = CHART_ONLY
            return result
        if result.timeframe_seconds not in FX_TIMEFRAMES:
            result.unavailable_reason = "currency charts do not have this candle size"
            return result
        instrument = await self._session.get(Instrument, result.instrument_id)
        if instrument is None:
            raise InstrumentNotFoundError(str(result.instrument_id))
        candles = await self._fx.candles(
            result.instrument_id, instrument.display_symbol, result.timeframe_seconds
        )
        result.notice = candles.notice
        if not candles.bars:
            result.unavailable_reason = candles.notice.message if candles.notice else None
            return result
        result.source = source
        first, last = candles.bars[0], candles.bars[-1]
        result.covered = [(first.bar_start_ns, last.bar_end_ns)]
        found = [b for b in candles.bars if start_ns <= b.bar_start_ns < end_ns]
        limit = max(1, min(limit, MAX_LIMIT))
        # the newest are kept: a chart that asked for too much still ends at now
        result.bars, result.truncated = found[-limit:], len(found) > limit
        result.complete = (
            candles.complete and not result.truncated and first.bar_start_ns <= start_ns
        )
        return result

    async def _gaps(
        self, instrument_id: uuid.UUID, provider: str, feed: str, timeframe: int
    ) -> list[GapInfo]:
        rows = await repo.open_gaps(
            self._session,
            instrument_id=instrument_id,
            provider_id=provider,
            feed_id=feed,
            data_kind="bars",
        )
        return [
            GapInfo(g.start_ns, g.end_ns, g.reason, g.status)
            for g in rows
            if g.timeframe_seconds == timeframe
        ]

    # -- latest ------------------------------------------------------------------------------
    async def get_latest(
        self, instrument_ids: list[uuid.UUID], *, now_ns: int | None = None
    ) -> list[LatestItem]:
        """Batched (M4.144): one query for every instrument's row (not one per instrument),
        one ``DISTINCT ON`` query per table per distinct resolved provider for the newest
        quote/trade/bar, and the session calendar loaded at most once per (type, MIC) pair —
        instead of the ~5 sequential per-instrument queries this used to run. Measured via
        ``scripts/bench_latest_api.py`` to miss the 100ms p95 target at 200 instruments before
        this change (docs/evidence/M04-gate.md, 2026-10-11)."""

        now = now_ns if now_ns is not None else int(datetime.now(UTC).timestamp() * 1e9)
        if not instrument_ids:
            return []
        contexts = await self._context_batch(instrument_ids)

        lineage: dict[uuid.UUID, tuple[str, str | None, MarketDataQuality]] = {}
        unavailable: dict[uuid.UUID, str] = {}
        for instrument_id in instrument_ids:
            provider, feed, quality, facts = await self._lineage(
                instrument_id, contexts[instrument_id], MarketDataPurpose.LATEST_UI, None
            )
            if provider is None or quality is None:
                unavailable[instrument_id] = str(facts.get("reason") or "no source is available")
            elif provider in MEMORY_ONLY_PROVIDERS and self._memory is None:
                unavailable[instrument_id] = CHART_ONLY
            else:
                lineage[instrument_id] = (provider, feed, quality)

        quotes = await self._newest_batch(LatestMarketQuote, lineage) if lineage else {}
        trades = await self._newest_batch(LatestMarketTrade, lineage) if lineage else {}
        bars = await self._newest_batch(LatestMarketBar, lineage) if lineage else {}
        calendars: dict[
            tuple[InstrumentType, str | None], SessionCalendar | ContinuousCalendar | None
        ] = {}

        items: list[LatestItem] = []
        for instrument_id in instrument_ids:
            if instrument_id in unavailable:
                items.append(
                    LatestItem(instrument_id, None, unavailable_reason=unavailable[instrument_id])
                )
                continue
            provider, default_feed, quality = lineage[instrument_id]
            quote = quotes.get(instrument_id)
            trade = trades.get(instrument_id)
            bar = bars.get(instrument_id)
            if provider in MEMORY_ONLY_PROVIDERS and self._memory is not None:
                # never what an earlier build may have stored
                quote, trade, bar = _latest_from_memory(self._memory, instrument_id)
            feed = next(
                (row.feed_id for row in (quote, trade, bar) if row is not None), default_feed
            )
            item = LatestItem(
                instrument_id,
                SourceInfo(provider, feed or "", quality),
                quote=quote,
                trade=trade,
                bar=bar,
            )
            last = max(
                (
                    ns
                    for ns in (
                        quote.event_time_ns if quote else None,
                        trade.event_time_ns if trade else None,
                        bar.last_observed_at_ns if bar else None,
                    )
                    if ns is not None
                ),
                default=None,
            )
            context = contexts[instrument_id]
            cache_key = (context.instrument_type, context.market_mic)
            if cache_key not in calendars:
                calendars[cache_key] = await self._calendar(context, now)
            calendar = calendars[cache_key]
            market = calendar.state_at(now) if calendar else MarketState.UNKNOWN
            last_close = calendar.last_close_ns(now) if calendar else None
            result = compute_freshness(
                FreshnessInput(
                    now_ns=now,
                    last_event_ns=last,
                    quality=quality,
                    market_state=market,
                    connection=ConnectionState.CONNECTED,
                    last_session_close_ns=last_close,
                    streaming_source=False,  # this is the stored snapshot, not a live link
                )
            )
            item.freshness, item.age_seconds = result.freshness, result.age_seconds
            item.freshness_reason = result.reason
            items.append(item)
        return items

    async def _context_batch(
        self, instrument_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, InstrumentContext]:
        """One query for every instrument, one for every distinct venue among them — the first
        id (in the caller's own order) absent from the result raises, exactly as the old
        per-instrument ``_context`` did for that same id (never a different one)."""

        rows = (
            await self._session.execute(
                select(Instrument).where(Instrument.instrument_id.in_(instrument_ids))
            )
        ).scalars()
        by_id = {row.instrument_id: row for row in rows}
        missing = next((i for i in instrument_ids if i not in by_id), None)
        if missing is not None:
            raise InstrumentNotFoundError(str(missing))
        venue_ids = {
            row.primary_venue_id for row in by_id.values() if row.primary_venue_id is not None
        }
        venues: dict[uuid.UUID, Venue] = {}
        if venue_ids:
            venue_rows = (
                await self._session.execute(select(Venue).where(Venue.venue_id.in_(venue_ids)))
            ).scalars()
            venues = {v.venue_id: v for v in venue_rows}
        contexts: dict[uuid.UUID, InstrumentContext] = {}
        for instrument_id in instrument_ids:
            instrument = by_id[instrument_id]
            venue = venues.get(instrument.primary_venue_id) if instrument.primary_venue_id else None
            contexts[instrument_id] = InstrumentContext(
                InstrumentType(instrument.instrument_type),
                venue.mic if venue else None,
                venue.country_code if venue else None,
            )
        return contexts

    async def _newest_batch(
        self, model: Any, lineage: dict[uuid.UUID, tuple[str, str | None, MarketDataQuality]]
    ) -> dict[uuid.UUID, Any]:
        """The single newest row per instrument, one ``DISTINCT ON (instrument_id)`` query per
        distinct provider among ``lineage`` (PostgreSQL-specific, like the rest of this
        project's SQL) instead of one query per instrument."""

        column = (
            model.event_time_ns if hasattr(model, "event_time_ns") else model.last_observed_at_ns
        )
        by_provider: dict[str, list[uuid.UUID]] = {}
        for instrument_id, (provider, _feed, _quality) in lineage.items():
            by_provider.setdefault(provider, []).append(instrument_id)
        result: dict[uuid.UUID, Any] = {}
        for provider, ids in by_provider.items():
            rows = (
                await self._session.execute(
                    select(model)
                    .where(model.instrument_id.in_(ids), model.provider_id == provider)
                    .distinct(model.instrument_id)
                    .order_by(model.instrument_id, column.desc())
                )
            ).scalars()
            for row in rows:
                result[row.instrument_id] = row
        return result

    async def _calendar(
        self, context: InstrumentContext, now_ns: int
    ) -> SessionCalendar | ContinuousCalendar | None:
        """Crypto never closes; U.S. equities use the STORED calendar when it has rows around
        ``now``; anything else has no calendar and its market state stays UNKNOWN."""

        if context.instrument_type is InstrumentType.CRYPTO_SPOT_PAIR:
            return ContinuousCalendar()
        if context.market_mic in US_MICS:
            today = datetime.fromtimestamp(now_ns / 1e9, tz=UTC).date()
            calendar = await repo.load_calendar(
                self._session,
                US_EQUITY_GROUP,
                today - timedelta(days=10),
                today + timedelta(days=2),
            )
            return calendar if calendar.has_rows else None
        return None

    async def session_calendar_for(
        self, instrument_id: uuid.UUID, first_ns: int, last_ns: int
    ) -> SessionCalendar | ContinuousCalendar | None:
        """The calendar that places the bars of ``[first_ns, last_ns]`` in sessions (VWAP anchors,
        M6.53): continuous for crypto, the STORED calendar for U.S. equities (the range of bars
        plus a week either side), None for a market with no stored sessions."""

        context = await self._context(instrument_id)
        if context.instrument_type is InstrumentType.CRYPTO_SPOT_PAIR:
            return ContinuousCalendar()
        if context.market_mic in US_MICS:
            first = datetime.fromtimestamp(first_ns / 1e9, tz=UTC).date()
            last = datetime.fromtimestamp(last_ns / 1e9, tz=UTC).date()
            calendar = await repo.load_calendar(
                self._session,
                US_EQUITY_GROUP,
                first - timedelta(days=7),
                last + timedelta(days=7),
            )
            return calendar if calendar.has_rows else None
        return None

    # -- coverage ----------------------------------------------------------------------------
    async def get_coverage(self, instrument_id: uuid.UUID) -> CoverageReport:
        await self._context(instrument_id)  # 404 for an unknown instrument
        report = CoverageReport(instrument_id)
        rows = (
            (
                await self._session.execute(
                    select(MarketDataCoverage)
                    .where(MarketDataCoverage.instrument_id == instrument_id)
                    .order_by(
                        MarketDataCoverage.provider_id,
                        MarketDataCoverage.feed_id,
                        MarketDataCoverage.timeframe_seconds,
                        MarketDataCoverage.coverage_start_ns,
                    )
                )
            )
            .scalars()
            .all()
        )
        for row in rows:
            report.series.append(
                {
                    "provider_id": row.provider_id,
                    "feed_id": row.feed_id,
                    "data_kind": row.data_kind,
                    "timeframe_seconds": None
                    if row.timeframe_seconds < 0
                    else row.timeframe_seconds,
                    "adjustment_mode": row.adjustment_mode or None,
                    "start_ns": row.coverage_start_ns,
                    "end_ns": row.coverage_end_ns,
                    "quality": row.quality,
                    "verified_at": row.verified_at,
                }
            )
        gaps = (
            (
                await self._session.execute(
                    select(MarketDataGap)
                    .where(
                        MarketDataGap.instrument_id == instrument_id,
                        MarketDataGap.status.in_(("OPEN", "WAITING_PROVIDER_WINDOW", "REPAIRING")),
                    )
                    .order_by(MarketDataGap.start_ns)
                )
            )
            .scalars()
            .all()
        )
        report.open_gaps = [GapInfo(g.start_ns, g.end_ns, g.reason, g.status) for g in gaps]
        return report

    # -- backfill planning -------------------------------------------------------------------
    async def plan_backfill(
        self,
        instrument_id: uuid.UUID,
        *,
        timeframe_seconds: int,
        start_ns: int,
        end_ns: int,
        now_ns: int,
        session_policy: SessionPolicy = SessionPolicy.ALL_PROVIDER,
        provider_preference: str | None = None,
    ) -> BackfillPlan:
        """Which source would serve this range and which intervals are actually missing. The
        browser never names a URL; a provider preference must pass the source policy."""

        context = await self._context(instrument_id)
        plan = BackfillPlan()
        provider, feed, quality, facts = await self._lineage(
            instrument_id, context, MarketDataPurpose.CHART, provider_preference
        )
        if provider is None or quality is None:
            plan.unavailable_reason = str(facts.get("reason") or "no source is available")
            return plan
        if provider in MEMORY_ONLY_PROVIDERS:
            plan.unavailable_reason = NO_DOWNLOAD
            return plan
        if feed is None:
            plan.unavailable_reason = f"{provider} has no feed configured for this instrument"
            return plan
        plan.source = SourceInfo(provider, feed, quality)
        request = BackfillRequest(
            instrument_id,
            provider,
            feed,
            timeframe_seconds,
            start_ns,
            end_ns,
            AdjustmentMode.RAW,
            session_policy,
        )
        missing, _ = await plan_missing(self._session, request)
        limits = SOURCE_LIMITS.get(provider)
        for interval in missing:
            clamped = clamp_to_provider(interval, timeframe_seconds, limits, now_ns)
            plan.notes.extend(n for n in clamped.notes if n not in plan.notes)
            if clamped.interval is not None:
                plan.missing.append(clamped.interval)
        plan.request = request
        return plan
