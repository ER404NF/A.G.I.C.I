"""The assistant over HTTP (M10.51): ``POST /api/v1/ai/turn`` streams one turn as server events.

Owner-only and CSRF-protected like every mutation. The browser may say which stored conversation
the turn belongs to, what its chart shows (an instrument, a timeframe, a visible range, the session
and scale modes) and, for a replay, the moment being studied (``as_of``); the server checks the
instrument, clamps the range to the decision time and fills in everything else itself
(``assistant/workspace.py``). The browser supplies no tools, no permissions, no model and no
history: the registry is built here, the permissions are the signed-in user's, and the model comes
from configuration.

Problems with the request (an unknown instrument, an impossible range, too many runs) are ordinary
HTTP errors BEFORE the stream starts. Once it has started, everything that can go wrong is a
``run.failed`` event with a named code, never a broken connection. The stream carries only the
events of M10.51; nothing of the model's hidden reasoning exists to send.

A run is recorded in the log (id, user, status, rounds, tools, evidence and citation counts,
tokens): never the question, the answer or any tool result. It is also stored (``ai_runs`` and its
tool calls and evidence), and a completed turn in a conversation adds its question and verified
answer to it. The earlier messages of a conversation are loaded by the server, never sent by the
browser, and go to the model as context, not evidence.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.api.dependencies import get_clock
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.routes.market_data import build_market_data_service
from trading_platform.assistant import permissions
from trading_platform.assistant.limits import RunLimiter, RunLimitExceeded
from trading_platform.assistant.orchestrator import Orchestrator
from trading_platform.assistant.persistence.recorder import CompositeRecorder, PersistingRecorder
from trading_platform.assistant.persistence.store import (
    ConversationNotFound,
    ConversationStore,
    history_text,
)
from trading_platform.assistant.providers.base import ChatMessage, LLMProvider
from trading_platform.assistant.providers.factory import open_provider
from trading_platform.assistant.run_manager import ActiveRun, RunManager
from trading_platform.assistant.runs import (
    MAX_QUESTION_CHARS,
    RunEvent,
    RunRecord,
    TurnRequest,
)
from trading_platform.assistant.sse import format_sse
from trading_platform.assistant.tools.assembly import build_registry
from trading_platform.assistant.tools.registry import Principal
from trading_platform.assistant.workspace import (
    MAX_TIMEFRAME_SECONDS,
    ChartRequest,
    UnknownInstrumentError,
    WorkspaceError,
    WorkspaceSnapshot,
    build_chart_context,
)
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.auth.service import AuthenticatedSession
from trading_platform.core.clock import Clock
from trading_platform.core.config import Settings, get_settings
from trading_platform.db.models.user import User
from trading_platform.marketdata.enums import SessionPolicy
from trading_platform.marketdata.query_service import MarketDataQueryService

router = APIRouter(prefix="/ai", tags=["ai"])
log = logging.getLogger("trading_platform.assistant")

ProviderMaker = Callable[[], AbstractAsyncContextManager[LLMProvider]]

SessionFactory = async_sessionmaker[AsyncSession]
MarketServiceMaker = Callable[[AsyncSession], MarketDataQueryService]

_limiter = RunLimiter()
_manager = RunManager()


def get_run_limiter() -> RunLimiter:
    return _limiter


def get_run_manager() -> RunManager:
    """The runs in this process (M10.101): they outlive the connection that started them."""

    return _manager


async def sse_frames(manager: RunManager, run: ActiveRun, after: int = 0) -> AsyncGenerator[str]:
    """A run's events from ``after`` on, as server-sent events. Closing this (a dropped connection)
    leaves the run going."""

    async for body in manager.subscribe(run, after):
        yield format_sse(body)


def get_session_factory(request: Request) -> SessionFactory:
    """The process-wide database session factory (tools open their own short sessions)."""

    factory: SessionFactory = request.app.state.session_factory
    return factory


def get_market_service_maker(
    settings: Annotated[Settings, Depends(get_settings)],
) -> MarketServiceMaker:
    """How the tools get the market data service: the same one the chart endpoints use."""

    def make(session: AsyncSession) -> MarketDataQueryService:
        return build_market_data_service(session, settings)

    return make


def get_provider_maker(settings: Annotated[Settings, Depends(get_settings)]) -> ProviderMaker:
    """How a turn gets its model. Opened inside the stream, so the connection to the provider lives
    exactly as long as the turn. Tests replace this dependency with a scripted provider."""

    def make() -> AbstractAsyncContextManager[LLMProvider]:
        return open_provider(settings, model=settings.ai.model_fast)

    return make


# -- the request --------------------------------------------------------------------------------
# A moment with a zone, in UTC. A time without a zone is refused, never read as local time.
Moment = Annotated[AwareDatetime, AfterValidator(lambda value: value.astimezone(UTC))]


class ChartIn(BaseModel):
    """What the browser says the chart shows. A claim, checked by the server."""

    model_config = ConfigDict(extra="forbid")

    instrument_id: uuid.UUID
    timeframe_seconds: Annotated[int, Field(ge=1, le=MAX_TIMEFRAME_SECONDS)]
    visible_from: Moment
    visible_to: Moment
    session_mode: SessionPolicy = SessionPolicy.REGULAR_ONLY
    scale_mode: Literal["PRICE", "LOG", "PERCENT", "INDEXED"] = "PRICE"


class TurnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, Field(min_length=1, max_length=MAX_QUESTION_CHARS)]
    conversation_id: uuid.UUID | None = None
    as_of: Moment | None = None
    chart: ChartIn | None = None


class LogRecorder:
    """Writes a summary of each run to the log. Nothing the user or the model wrote is in it."""

    async def save(self, record: RunRecord) -> None:
        log.info(
            "assistant run %s user=%s status=%s error=%s rounds=%d tools=%s evidence=%d "
            "citations=%d regenerations=%d insufficient=%s tokens=%s as_of=%s",
            record.run_id,
            record.user_id,
            record.status.value if record.status else None,
            record.error_code,
            record.rounds,
            [entry.tool for entry in record.tool_trace],
            len(record.evidence),
            len(record.citations),
            record.regenerations,
            record.insufficient_evidence,
            record.usage.total_tokens if record.usage else None,
            record.as_of.isoformat() if record.as_of else None,
        )


SSE_HEADERS = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}


# -- the route ----------------------------------------------------------------------------------
@router.post(
    "/turn",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"text/event-stream": {}}, "description": "A stream of run events."}
    },
)
async def ai_turn(
    body: TurnIn,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    owner: Annotated[User, Depends(require_owner)],
    settings: Annotated[Settings, Depends(get_settings)],
    clock: Annotated[Clock, Depends(get_clock)],
    limiter: Annotated[RunLimiter, Depends(get_run_limiter)],
    manager: Annotated[RunManager, Depends(get_run_manager)],
    provider_maker: Annotated[ProviderMaker, Depends(get_provider_maker)],
    sessions: Annotated[SessionFactory, Depends(get_session_factory)],
    market: Annotated[MarketServiceMaker, Depends(get_market_service_maker)],
) -> StreamingResponse:
    history: tuple[ChatMessage, ...] = ()
    as_of = body.as_of
    if body.conversation_id is not None:
        try:
            async with sessions() as session:
                store = ConversationStore(session)
                binding = await store.binding(owner.id, body.conversation_id)
                stored = await store.recent_messages(owner.id, body.conversation_id)
        except ConversationNotFound as exc:
            raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Conversation not found.") from exc
        if binding.scope == "REPLAY_BOUND":
            # a replay conversation never silently goes live, and never studies another moment
            if as_of is not None and as_of != binding.as_of:
                raise ApiError(
                    ErrorCode.VALIDATION_ERROR,
                    "This conversation is bound to a replay time; a question's time must match it.",
                )
            as_of = binding.as_of
        if (
            binding.scope == "INSTRUMENT_BOUND"
            and body.chart is not None
            and body.chart.instrument_id != binding.instrument_id
        ):
            raise ApiError(
                ErrorCode.VALIDATION_ERROR,
                "This conversation is about a different instrument than the chart.",
            )
        history = tuple(
            ChatMessage(m.role, text) for m in stored if (text := history_text(m.role, m.content))
        )

    workspace: WorkspaceSnapshot | None = None
    if body.chart is not None:
        decision: datetime = as_of or clock.now()
        try:
            claim = ChartRequest(
                body.chart.instrument_id,
                body.chart.timeframe_seconds,
                body.chart.visible_from,
                body.chart.visible_to,
                body.chart.session_mode.value,
                body.chart.scale_mode,
            )
            async with sessions() as session:
                context = await build_chart_context(
                    session,
                    market(session),
                    claim,
                    decision=decision,
                    point_in_time=as_of is not None,
                )
        except UnknownInstrumentError as exc:
            raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Instrument not found.") from exc
        except WorkspaceError as exc:
            raise ApiError(ErrorCode.VALIDATION_ERROR, f"The chart is not valid: {exc}") from exc
        workspace = WorkspaceSnapshot(context)

    try:
        turn = TurnRequest(
            question=body.question,
            principal=Principal(owner.id, permissions.OWNER_PERMISSIONS),
            model=settings.ai.model_fast,
            as_of=as_of,
            history=history,
            conversation_id=body.conversation_id,
            workspace=workspace,
        )
    except ValueError as exc:  # for example a question of only spaces
        raise ApiError(ErrorCode.VALIDATION_ERROR, f"The question is not valid: {exc}") from exc

    try:
        lease = limiter.acquire(owner.id)
    except RunLimitExceeded as exc:
        raise ApiError(
            ErrorCode.RATE_LIMITED,
            f"Too many assistant requests: {exc.reason}. Try again shortly.",
            details={"retry_after_seconds": int(exc.retry_after_seconds) + 1},
        ) from exc

    async def produce() -> AsyncIterator[RunEvent]:
        async with provider_maker() as provider:
            orchestrator = Orchestrator(
                provider,
                build_registry(sessions, market),
                CompositeRecorder(LogRecorder(), PersistingRecorder(sessions, clock)),
                clock=clock,
            )
            async for event in orchestrator.run(turn):
                yield event

    # the run belongs to the server: it goes on if this connection drops, can be read again with
    # ``GET /ai/runs/{id}/events`` and is stopped with ``POST /ai/runs/{id}/cancel``; its place
    # under the limits is given back when it ENDS
    run = manager.start(owner.id, produce, release=lease.release)
    return StreamingResponse(
        sse_frames(manager, run),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )
