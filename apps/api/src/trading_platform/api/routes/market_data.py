"""``/api/v1/market-data`` read routes (M4.75-M4.77).

Owner-only and read-only: nothing here calls a provider. Two contract rules matter to clients:

* every nanosecond timestamp is a DECIMAL STRING (``"1700000040000000000"``): epoch-nanoseconds
  exceed 2^53, so a JSON number would silently lose precision in a browser;
* prices and volumes are decimal strings too, and a missing value is ``null``, never ``0``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.auth.dependencies import require_owner
from trading_platform.core.config import Settings, get_settings, provider_credentials_present
from trading_platform.db.models.user import User
from trading_platform.marketdata.enums import SessionPolicy
from trading_platform.marketdata.fx_history import FX_HISTORY, FxHistory
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.parquet_store import BARS_SUBPATH, HistoricalBarStore
from trading_platform.marketdata.providers.limits import SOURCE_LIMITS, SourceLimits
from trading_platform.marketdata.providers.policy import (
    DEFAULT_RULES,
    DeploymentMode,
    SourcePolicy,
)
from trading_platform.marketdata.providers.resolver import MarketDataResolver, ResolverConfig
from trading_platform.marketdata.query_service import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    BarsResult,
    GapInfo,
    InstrumentNotFoundError,
    LatestItem,
    MarketDataQueryService,
)
from trading_platform.marketdata.service_wiring import resolver_config, source_policy

router = APIRouter(prefix="/market-data", tags=["market-data"])

ALPACA_CREDENTIALS = ("ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY")
# M4 ships as a single-owner local install; a PUBLIC deployment mode arrives with hosting work.
DEPLOYMENT_MODE = DeploymentMode.LOCAL_PERSONAL


def _ns(value: int | None) -> str | None:
    return None if value is None else str(value)


def _dec(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


# -- response models --------------------------------------------------------------------------
class SourceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str
    feed_id: str
    quality: str


class GapOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_ns: str
    end_ns: str
    reason: str
    status: str


class BarOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bar_start_ns: str
    bar_end_ns: str
    open: str
    high: str
    low: str
    close: str
    volume: str
    vwap: str | None
    trade_count: int | None
    session_kind: str
    revision: int
    settlement_state: str
    aggregation_origin: str


class CoverageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    complete: bool
    covered: list[tuple[str, str]]
    gaps: list[GapOut]


class NoticeOut(BaseModel):
    """Something the person looking at the chart should know, with or without candles."""

    model_config = ConfigDict(extra="forbid")

    code: str
    message: str


class BarsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: uuid.UUID
    timeframe_seconds: int
    source: SourceOut | None
    unavailable_reason: str | None
    notice: NoticeOut | None
    requested_provider: str | None
    fallback_reason: str | None
    quality_changed: bool
    coverage: CoverageOut
    truncated: bool
    excluded_unknown_session: int
    bars: list[BarOut]


class LatestQuoteOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bid_price: str | None
    bid_size: str | None
    ask_price: str | None
    ask_size: str | None
    event_time_ns: str
    received_at_ns: str


class LatestTradeOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    price: str
    size: str
    event_time_ns: str
    received_at_ns: str


class LatestBarOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeframe_seconds: int
    bar_start_ns: str
    open: str
    high: str
    low: str
    close: str
    volume: str
    revision: int
    settlement_state: str


class LatestItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: uuid.UUID
    source: SourceOut | None
    unavailable_reason: str | None
    freshness: str
    age_seconds: float | None
    freshness_reason: str
    quote: LatestQuoteOut | None
    trade: LatestTradeOut | None
    bar: LatestBarOut | None


class LatestResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[LatestItemOut]


class CoverageSeriesOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str
    feed_id: str
    data_kind: str
    timeframe_seconds: int | None
    adjustment_mode: str | None
    start_ns: str
    end_ns: str
    quality: str
    verified_at: datetime


class CoverageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: uuid.UUID
    series: list[CoverageSeriesOut]
    open_gaps: list[GapOut]
    note: str = "Coverage is not completeness: open gaps are the authoritative list of known holes."


class SourceLimitsOut(BaseModel):
    """Recorded provider limits: ``providers/limits.py`` says where each one came from."""

    model_config = ConfigDict(extra="forbid")

    coverage: str
    max_live_symbols: int | None
    history_start: str | None
    historical_requests_per_minute: int | None
    recent_history_restriction_minutes: int | None
    intraday_history_days: int | None
    max_candles_per_request: int | None
    consolidated: bool
    official: bool

    @classmethod
    def of(cls, limits: SourceLimits) -> SourceLimitsOut:
        return cls(
            coverage=limits.coverage,
            max_live_symbols=limits.max_live_symbols,
            history_start=limits.history_start,
            historical_requests_per_minute=limits.historical_requests_per_minute,
            recent_history_restriction_minutes=limits.recent_history_restriction_minutes,
            intraday_history_days=limits.intraday_history_days,
            max_candles_per_request=limits.max_candles_per_request,
            consolidated=limits.consolidated,
            official=limits.official,
        )


class SourceRuleOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str
    quality: str
    enabled: bool
    configured: bool | None
    allowed_purposes: list[str]
    allowed_deployment_modes: list[str]
    limits: SourceLimitsOut | None


class SourcesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deployment_mode: str
    sources: list[SourceRuleOut]


# -- dependencies -----------------------------------------------------------------------------
def _resolver_config() -> ResolverConfig:
    return resolver_config(provider_credentials_present)


def _policy() -> SourcePolicy:
    return source_policy(_resolver_config())


def build_market_data_service(
    session: AsyncSession, settings: Settings, *, fx: FxHistory | None = None
) -> MarketDataQueryService:
    """The one way the market data service is built, for the chart routes and for the assistant.
    Only the chart passes ``fx``: the assistant may not see prices that cannot be kept."""

    policy = _policy()
    root = settings.data.root.joinpath(*BARS_SUBPATH)
    return MarketDataQueryService(
        session,
        HistoricalBarStore(root),
        MarketDataResolver(policy, _resolver_config()),
        policy,
        deployment_mode=DEPLOYMENT_MODE,
        fx=fx,
    )


def get_market_data_service(
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> MarketDataQueryService:
    # some of these prices may not be stored, and a browser's cache is a file on the disk
    response.headers["Cache-Control"] = "no-store"
    return build_market_data_service(session, settings, fx=FX_HISTORY)


def _gap(g: GapInfo) -> GapOut:
    return GapOut(start_ns=str(g.start_ns), end_ns=str(g.end_ns), reason=g.reason, status=g.status)


def _bars_response(result: BarsResult) -> BarsResponse:
    return BarsResponse(
        instrument_id=result.instrument_id,
        timeframe_seconds=result.timeframe_seconds,
        source=(
            SourceOut(
                provider_id=result.source.provider_id,
                feed_id=result.source.feed_id,
                quality=result.source.quality.value,
            )
            if result.source
            else None
        ),
        unavailable_reason=result.unavailable_reason,
        notice=(
            NoticeOut(code=result.notice.code, message=result.notice.message)
            if result.notice
            else None
        ),
        requested_provider=result.requested_provider,
        fallback_reason=result.fallback_reason,
        quality_changed=result.quality_changed,
        coverage=CoverageOut(
            complete=result.complete,
            covered=[(str(a), str(b)) for a, b in result.covered],
            gaps=[_gap(g) for g in result.gaps],
        ),
        truncated=result.truncated,
        excluded_unknown_session=result.excluded_unknown_session,
        bars=[
            BarOut(
                bar_start_ns=str(b.bar_start_ns),
                bar_end_ns=str(b.bar_end_ns),
                open=format(b.open, "f"),
                high=format(b.high, "f"),
                low=format(b.low, "f"),
                close=format(b.close, "f"),
                volume=format(b.volume, "f"),
                vwap=_dec(b.vwap),
                trade_count=b.trade_count,
                session_kind=b.session_kind.value,
                revision=b.revision,
                settlement_state=b.settlement_state.value,
                aggregation_origin=b.aggregation_origin.value,
            )
            for b in result.bars
        ],
    )


def _to_ns(moment: datetime) -> int:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)  # a bare timestamp is read as UTC, never local time
    return int(moment.timestamp()) * NS_PER_SECOND + moment.microsecond * 1000


# -- routes -----------------------------------------------------------------------------------
@router.get("/bars", response_model=BarsResponse)
async def get_bars(
    _owner: Annotated[User, Depends(require_owner)],
    service: Annotated[MarketDataQueryService, Depends(get_market_data_service)],
    instrument_id: uuid.UUID,
    timeframe: Annotated[int, Query(ge=1, le=7 * 86400, description="seconds")],
    start: datetime,
    end: datetime,
    session_policy: SessionPolicy = SessionPolicy.REGULAR_ONLY,
    provider_preference: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> BarsResponse:
    start_ns, end_ns = _to_ns(start), _to_ns(end)
    if not start_ns < end_ns:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "`start` must be before `end`.")
    try:
        result = await service.get_bars(
            instrument_id,
            timeframe_seconds=timeframe,
            start_ns=start_ns,
            end_ns=end_ns,
            session_policy=session_policy,
            provider_preference=provider_preference,
            limit=limit,
        )
    except InstrumentNotFoundError as exc:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Instrument not found.") from exc
    return _bars_response(result)


def _latest_item(item: LatestItem) -> LatestItemOut:
    return LatestItemOut(
        instrument_id=item.instrument_id,
        source=(
            SourceOut(
                provider_id=item.source.provider_id,
                feed_id=item.source.feed_id,
                quality=item.source.quality.value,
            )
            if item.source
            else None
        ),
        unavailable_reason=item.unavailable_reason,
        freshness=item.freshness.value,
        age_seconds=item.age_seconds,
        freshness_reason=item.freshness_reason,
        quote=(
            LatestQuoteOut(
                bid_price=_dec(item.quote.bid_price),
                bid_size=_dec(item.quote.bid_size),
                ask_price=_dec(item.quote.ask_price),
                ask_size=_dec(item.quote.ask_size),
                event_time_ns=str(item.quote.event_time_ns),
                received_at_ns=str(item.quote.received_at_ns),
            )
            if item.quote
            else None
        ),
        trade=(
            LatestTradeOut(
                price=format(item.trade.price, "f"),
                size=format(item.trade.size, "f"),
                event_time_ns=str(item.trade.event_time_ns),
                received_at_ns=str(item.trade.received_at_ns),
            )
            if item.trade
            else None
        ),
        bar=(
            LatestBarOut(
                timeframe_seconds=item.bar.timeframe_seconds,
                bar_start_ns=str(item.bar.bar_start_ns),
                open=format(item.bar.open, "f"),
                high=format(item.bar.high, "f"),
                low=format(item.bar.low, "f"),
                close=format(item.bar.close, "f"),
                volume=format(item.bar.volume, "f"),
                revision=item.bar.revision,
                settlement_state=item.bar.settlement_state,
            )
            if item.bar
            else None
        ),
    )


@router.get("/latest", response_model=LatestResponse)
async def get_latest(
    _owner: Annotated[User, Depends(require_owner)],
    service: Annotated[MarketDataQueryService, Depends(get_market_data_service)],
    instrument_ids: Annotated[list[uuid.UUID], Query(min_length=1, max_length=200)],
) -> LatestResponse:
    try:
        items = await service.get_latest(list(dict.fromkeys(instrument_ids)))
    except InstrumentNotFoundError as exc:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Instrument not found.") from exc
    return LatestResponse(items=[_latest_item(i) for i in items])


@router.get("/coverage/{instrument_id}", response_model=CoverageResponse)
async def get_coverage(
    _owner: Annotated[User, Depends(require_owner)],
    service: Annotated[MarketDataQueryService, Depends(get_market_data_service)],
    instrument_id: uuid.UUID,
) -> CoverageResponse:
    try:
        report = await service.get_coverage(instrument_id)
    except InstrumentNotFoundError as exc:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Instrument not found.") from exc
    series: list[dict[str, Any]] = [
        {**row, "start_ns": str(row["start_ns"]), "end_ns": str(row["end_ns"])}
        for row in report.series
    ]
    return CoverageResponse(
        instrument_id=report.instrument_id,
        series=[CoverageSeriesOut(**row) for row in series],
        open_gaps=[_gap(g) for g in report.open_gaps],
    )


class LiveProviderOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str
    feed_id: str
    state: str  # a ConnectionState, or IDLE / STARTING / RESTART_PENDING / a halting state
    halted: str | None
    wanted_instruments: int
    subscribed: list[str]
    snapshot_only: list[str]  # wanted but beyond the symbol budget: never hidden
    unmapped_instruments: int
    app_max: int
    provider_max: int
    sessions_started: int
    last_message_age_seconds: float | None
    last_error: str | None
    messages: int = 0
    events: int = 0
    quarantined: int = 0
    reconnects: int = 0
    sequence_gaps: int = 0
    duplicates_or_out_of_order: int = 0
    flushes: int = 0
    flush_failures: int = 0
    bars_written: int = 0
    bars_rejected: int = 0
    bars_dropped: int = 0
    gaps_raised: int = 0


class GapRepairStatusOut(BaseModel):
    """The scanner that queues repairs for the gaps a dropped stream leaves (ADR-0084)."""

    model_config = ConfigDict(extra="forbid")

    scans: int
    enqueued: int
    last_error: str | None  # an exception TYPE name, never a message


class LiveStatusResponse(BaseModel):
    """Health of the always-on live runtime (M4.66-M4.67): who owns the provider streams, and for
    each provider the connection state and everything that went wrong. Credentials never appear."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool
    owner: bool
    lease_lost: bool
    lease_losses: int
    lease_error: str | None
    browser_clients: int
    unrouted_subscriptions: int
    unconfigured: dict[str, str]
    gap_repair: GapRepairStatusOut | None = None  # None when no scanner runs
    providers: list[LiveProviderOut]


@router.get("/live-status", response_model=LiveStatusResponse)
async def get_live_status(
    request: Request, _owner: Annotated[User, Depends(require_owner)]
) -> LiveStatusResponse:
    runtime = getattr(request.app.state, "live_runtime", None)
    if runtime is None:
        return LiveStatusResponse(
            enabled=False,
            owner=False,
            lease_lost=False,
            lease_losses=0,
            lease_error=None,
            browser_clients=0,
            unrouted_subscriptions=0,
            unconfigured={},
            providers=[],
        )
    return LiveStatusResponse(enabled=True, **runtime.status())


@router.get("/sources", response_model=SourcesResponse)
async def get_sources(_owner: Annotated[User, Depends(require_owner)]) -> SourcesResponse:
    """Source policy and configuration state. Credentials are reported only as a boolean
    (``configured``); no key, header or token can appear here."""

    policy = _policy()
    keyed = _resolver_config()
    configured = {"alpaca": keyed.alpaca_configured, "tiingo": keyed.tiingo_configured}
    sources = [
        SourceRuleOut(
            provider_id=rule.provider_id,
            quality=rule.quality.value,
            enabled=policy.is_enabled(rule.provider_id),
            configured=configured.get(rule.provider_id),
            allowed_purposes=sorted(p.value for p in rule.allowed_purposes),
            allowed_deployment_modes=sorted(m.value for m in rule.allowed_deployment_modes),
            limits=(
                SourceLimitsOut.of(SOURCE_LIMITS[rule.provider_id])
                if rule.provider_id in SOURCE_LIMITS
                else None
            ),
        )
        for rule in DEFAULT_RULES.values()
        # switched off for its terms: not offered, so not named
        if rule.provider_id not in ("alpaca", "coinbase_exchange")
        or policy.is_enabled(rule.provider_id)
    ]
    return SourcesResponse(deployment_mode=DEPLOYMENT_MODE.value, sources=sources)
