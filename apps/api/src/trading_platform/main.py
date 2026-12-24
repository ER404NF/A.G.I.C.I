"""FastAPI application factory (M1.5.3).

Source: spec/milestones/M01.md, M1.5.3 (`main.py`) and M1.5.4 (API
version prefix). ``create_app()`` performs, in order, the 11 steps
M1.5.3 requires: resolve settings; configure logging once; construct
the FastAPI app; register the lifespan handler; register request-ID
middleware; register CORS only in cross-origin development mode;
register error handlers; register the ``/api/v1`` router; register
``/health/live``/``/health/ready``; expose the OpenAPI schema (FastAPI
does this automatically); and avoid network calls at import time (this
module performs none at the module level — everything happens inside
``create_app()``).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from trading_platform.api.desktop_web import DesktopHostMiddleware, serve_web_build
from trading_platform.api.errors import ApiError, ErrorCode, internal_error_envelope
from trading_platform.api.indicator_live import create_indicator_hub
from trading_platform.api.market_ws import resolver_for
from trading_platform.api.router import router as api_router
from trading_platform.api.routes.agent_status import apply_chat_limit
from trading_platform.api.routes.ai import get_run_limiter, get_run_manager
from trading_platform.api.user_events import UserEventHub
from trading_platform.core.clock import SystemClock
from trading_platform.core.config import Settings, get_settings
from trading_platform.core.constants import API_VERSION_PREFIX, APP_VERSION
from trading_platform.core.logging import (
    LogEvent,
    configure_logging,
    get_current_request_id,
    log_event,
)
from trading_platform.core.rate_limit import InProcessRateLimiter
from trading_platform.data_sources.config_loader import load_registry_from_yaml
from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
from trading_platform.db.engine import create_database_engine
from trading_platform.db.session import create_session_factory
from trading_platform.execution.engine import DemoEngine
from trading_platform.exposure.collector import build_collector
from trading_platform.health.router import router as health_router
from trading_platform.instruments.fx_pairs import ensure_fx_pairs
from trading_platform.local_ai.hardware import detect_hardware
from trading_platform.marketdata.bus import MarketDataBus, RejectReason, Resolution
from trading_platform.marketdata.live_wiring import build_live_runtime
from trading_platform.marketdata.service_wiring import resolver_config
from trading_platform.news.live_events import EventPublisher, LiveStats
from trading_platform.observability.request_context import (
    RequestContextMiddleware,
    apply_security_headers,
)
from trading_platform.observability.telemetry import configure_telemetry, shutdown_telemetry

logger = logging.getLogger(__name__)


def _sanitize_validation_errors(
    errors: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Keep only ``type``/``loc``/``msg`` — never forward pydantic's raw
    ``input`` value, since a rejected field might be a password/token
    (M1.17: "secrets never appear in details")."""

    return [{"type": e.get("type"), "loc": e.get("loc"), "msg": e.get("msg")} for e in errors]


def _request_id_from(request: Request) -> str | None:
    """Prefer the request-scoped state `RequestContextMiddleware` set
    directly on the ASGI scope — reliable even inside
    `ServerErrorMiddleware`'s handler, which runs outside that
    middleware's own `with bind_log_context(...)` block (see
    `handle_unhandled_exception`'s note). Falls back to the context
    variable for defense in depth."""

    state_request_id = getattr(request.state, "request_id", None)
    return state_request_id or get_current_request_id()


def _finalize_error_response(
    status_code: int, content: dict[str, Any], request_id: str | None, *, https: bool = False
) -> JSONResponse:
    """Every error envelope gets `X-Request-ID` and the M1.31 security headers stamped explicitly,
    rather than assuming `RequestContextMiddleware` will do it: for the bare-`Exception` handler
    specifically it structurally cannot (see `handle_unhandled_exception`)."""

    response = JSONResponse(status_code=status_code, content=content)
    if request_id is not None:
        response.headers["X-Request-ID"] = request_id
    apply_security_headers(response.headers, content_type="application/json", https=https)
    return response


WS_CLOSE_GOING_AWAY = 1001
# M9.27: how long shutdown waits for the live event publisher to finish its poll
LIVE_STOP_GRACE_SECONDS = 2.0
# The live market-data runtime ends its streams, writes what is still buffered (a final flush
# that is retried) and releases its lease: cancelling it half way would lose buffered bars, so it
# gets longer.
LIVE_RUNTIME_STOP_GRACE_SECONDS = 10.0


async def _close_websockets(app: FastAPI) -> None:
    """Close every open system WebSocket with 1001 ("going away") so
    clients see a deliberate shutdown and reconnect (M1.14's client
    policy), rather than an abnormal drop. One misbehaving connection
    must not stop the rest — or the DB/telemetry teardown after it."""

    for websocket in list(app.state.ws_connections):
        try:
            await websocket.close(code=WS_CLOSE_GOING_AWAY)
        except Exception:
            logger.debug("websocket already closed during shutdown", exc_info=True)
    app.state.ws_connections.clear()


async def _add_fx_pairs(app: FastAPI) -> None:
    """ADR-0102: make the currency pairs searchable. A failure is logged, never fatal."""

    try:
        async with app.state.session_factory() as session, session.begin():
            await ensure_fx_pairs(session, now=SystemClock().now())
    except Exception:
        logger.exception("could not add the currency pairs")


def _build_lifespan(settings: Settings) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """M1.20: `configure_telemetry`/`shutdown_telemetry` are OTEL_ENABLED-gated
    no-ops by default, so wiring them in here costs nothing when
    telemetry is disabled (the default) and gives the hook a real
    caller instead of leaving it dead code.

    M1.7.3: one `AsyncEngine` per process, created here (not at import
    time — M1.5.3 requires no network calls at import) and stored on
    `app.state.db_engine` for `health/router.py`'s readiness check to
    use. `create_async_engine` is lazy — this never actually opens a
    connection, so it's safe to do unconditionally even though this
    development environment has no reachable PostgreSQL (verified: the
    app still starts and every existing route still works, confirmed
    by running the full test suite after wiring this in, not assumed
    from reading SQLAlchemy's docs alone).
    """

    @asynccontextmanager
    async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
        log_event(logger, logging.INFO, LogEvent.APP_STARTING, "application starting")
        configure_telemetry(settings)
        app.state.db_engine = create_database_engine(settings)
        app.state.session_factory = create_session_factory(app.state.db_engine)
        # M6.130: live indicator values ride the same market-data socket; the hub calculates them
        # here, from the bars the bus carries, and every bar the bus publishes reaches it once
        app.state.indicator_hub = create_indicator_hub(app.state.session_factory, settings)
        app.state.market_data_bus.add_bar_observer(app.state.indicator_hub.on_bar)
        # M9.27: push newly written market events to every open system WebSocket
        app.state.live_event_stats = None
        live_stop = asyncio.Event()
        live_task: asyncio.Task[None] | None = None
        if settings.news_live_event_poll_seconds > 0:
            stats = LiveStats()
            app.state.live_event_stats = stats
            publisher = EventPublisher(
                app.state.session_factory,
                app.state.user_event_hub,
                SystemClock(),
                poll_seconds=settings.news_live_event_poll_seconds,
                stats=stats,
            )
            live_task = asyncio.create_task(publisher.run(live_stop))
        # M4.66-M4.67: the live market-data runtime lives beside the API; one process owns the
        # provider streams (PostgreSQL lease), the others only serve HTTP
        app.state.live_runtime = None
        runtime_task: asyncio.Task[None] | None = None
        # the installed app has them without a token too: they are all it can find (ADR-0103)
        if settings.desktop_mode or (
            settings.market_data_live_enabled and resolver_config().tiingo_configured
        ):
            await _add_fx_pairs(app)
        if settings.market_data_live_enabled:
            runtime = build_live_runtime(
                settings,
                engine=app.state.db_engine,
                session_factory=app.state.session_factory,
                bus=app.state.market_data_bus,
            )
            runtime.attach()
            app.state.live_runtime = runtime
            runtime_task = asyncio.create_task(runtime.run(), name="live-market-runtime")
        # ADR-0101: demo (PAPER) order matching, only where live quotes can arrive
        demo_stop = asyncio.Event()
        demo_task: asyncio.Task[None] | None = None
        app.state.demo_engine = None
        if settings.market_data_live_enabled:
            engine = DemoEngine(app.state.session_factory, app.state.market_data_bus, resolver_for)
            app.state.demo_engine = engine
            demo_task = asyncio.create_task(engine.run(demo_stop), name="demo-trading-engine")
        # ADR-0105: physical exposure. It contacts nothing until the user turns the page on.
        exposure_stop = asyncio.Event()
        exposure_task: asyncio.Task[None] | None = None
        exposure_fetcher: HttpDirectoryFetcher | None = None
        app.state.exposure_collector = None
        if settings.exposure_collector_enabled:
            collector, exposure_fetcher = build_collector(
                app.state.session_factory,
                SystemClock(),
                load_registry_from_yaml(settings.data_source_config),
            )
            app.state.exposure_collector = collector
            exposure_task = asyncio.create_task(
                collector.run(exposure_stop), name="exposure-collector"
            )
        # how many assistant chats may run at once follows this computer (local_ai), never fewer
        # than the limiter's own floor of one
        apply_chat_limit(get_run_limiter(), detect_hardware())
        log_event(logger, logging.INFO, LogEvent.APP_STARTED, "application started")
        yield
        log_event(logger, logging.INFO, LogEvent.APP_STOPPING, "application stopping")
        # M1.40 API shutdown order: stop accepting new app-level work,
        # close WebSocket connections with an appropriate code, then
        # close the DB engine/pool, then telemetry.
        app.state.shutting_down = True
        # assistant runs belong to the server, so they must be stopped before the database goes
        await get_run_manager().shutdown()
        exposure_stop.set()
        if exposure_task is not None:
            try:
                await asyncio.wait_for(exposure_task, timeout=LIVE_STOP_GRACE_SECONDS)
            except TimeoutError:
                logger.warning("the exposure collector did not stop in time and was cancelled")
        if exposure_fetcher is not None:
            await exposure_fetcher.aclose()
        demo_stop.set()
        if demo_task is not None:  # before the feed it listens to goes away
            try:
                await asyncio.wait_for(demo_task, timeout=LIVE_STOP_GRACE_SECONDS)
            except TimeoutError:
                logger.warning("the demo trading engine did not stop in time and was cancelled")
        if runtime_task is not None:
            app.state.live_runtime.stop()
            try:  # the runtime ends its streams gracefully and writes what is buffered
                await asyncio.wait_for(runtime_task, timeout=LIVE_RUNTIME_STOP_GRACE_SECONDS)
            except TimeoutError:
                logger.warning("the live market-data runtime did not stop in time: cancelled")
            except Exception:  # noqa: BLE001 - shutdown goes on; the cause is in the log
                logger.exception("the live market-data runtime ended with an error")
        live_stop.set()
        if live_task is not None:
            try:  # a graceful stop first; wait_for cancels the task if it does not come in time
                await asyncio.wait_for(live_task, timeout=LIVE_STOP_GRACE_SECONDS)
            except TimeoutError:
                logger.warning("the live event publisher did not stop in time and was cancelled")
        await _close_websockets(app)
        await app.state.db_engine.dispose()
        shutdown_telemetry()

    return _lifespan


class _NoSources:
    def resolve(self, instrument_id: object, channel: object) -> Resolution:
        return Resolution(rejected=RejectReason.SOURCE_UNAVAILABLE)


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings if settings is not None else get_settings()
    configure_logging(resolved_settings)

    app = FastAPI(
        title=resolved_settings.app_name,
        version=APP_VERSION,
        lifespan=_build_lifespan(resolved_settings),
        # the installed app has no use for the API browser, whose page loads scripts from a CDN
        openapi_url=None if resolved_settings.desktop_mode else "/openapi.json",
    )

    # M1.22: one in-process login limiter per app (single-process limits
    # documented on `InProcessRateLimiter`). On `app.state` at build time,
    # not in the lifespan, so it exists even where the lifespan never runs.
    app.state.login_rate_limiter = InProcessRateLimiter(SystemClock())
    # M1.40: open system WebSockets (closed on shutdown) + the flag that
    # makes new work get refused once shutdown has begun.
    app.state.ws_connections = set()
    # M7.87: per-user event fan-out to the system socket (drawing changes, resync).
    app.state.user_event_hub = UserEventHub()
    app.state.shutting_down = False
    # M4.66: the browser fan-out bus. Subscriptions are resolved per request by the WebSocket
    # handler, so the default resolver refuses everything (no implicit sources).
    app.state.market_data_bus = MarketDataBus(_NoSources())

    app.add_middleware(RequestContextMiddleware)

    # ADR-0103: the desktop launcher's API process sets this to a function that ends the server
    # with the "start me again" exit status. None everywhere else: no restart is possible.
    app.state.request_restart = None

    # ADR-0103: the installed app is one origin, so it never needs CORS
    if resolved_settings.app_env == "development" and not resolved_settings.desktop_mode:
        # M1.10: explicit methods/headers only — never "*" alongside
        # allow_credentials=True (FastAPI/Starlette forbids the
        # combination in spirit even where not rejected outright, and
        # the spec is explicit: "allow_methods = explicit needed
        # methods"). GET/POST cover every M1.5.4 initial route; the
        # header list covers CSRF (M1.8.5) and JSON bodies.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[resolved_settings.app_frontend_origin],
            allow_credentials=True,
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID", "Idempotency-Key"],
        )

    @app.exception_handler(ApiError)
    async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        request_id = _request_id_from(request)
        envelope = exc.to_envelope(request_id=request_id)
        return _finalize_error_response(
            exc.status_code, envelope.model_dump(), request_id, https=request.url.scheme == "https"
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        request_id = _request_id_from(request)
        api_error = ApiError(
            ErrorCode.VALIDATION_ERROR,
            "Request validation failed",
            details={"errors": _sanitize_validation_errors(exc.errors())},
        )
        envelope = api_error.to_envelope(request_id=request_id)
        return _finalize_error_response(
            api_error.status_code,
            envelope.model_dump(),
            request_id,
            https=request.url.scheme == "https",
        )

    @app.exception_handler(Exception)
    async def handle_unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
        # NOTE: Starlette routes any handler registered for the bare
        # `Exception` class through `ServerErrorMiddleware`, which is
        # always the OUTERMOST middleware — *outside* every
        # `add_middleware()`-registered layer, including
        # `RequestContextMiddleware` above (confirmed directly: its
        # header-mutating `send` wrapper is never even invoked for this
        # path). That's why this handler stamps `X-Request-ID` and the
        # M1.31 security headers on its own response explicitly, via
        # `_finalize_error_response`, rather than relying on the
        # middleware to do it — the middleware physically cannot reach
        # this response.
        logger.exception("unhandled exception")
        request_id = _request_id_from(request)
        envelope = internal_error_envelope(request_id=request_id)
        return _finalize_error_response(
            500, envelope.model_dump(), request_id, https=request.url.scheme == "https"
        )

    app.include_router(health_router)
    app.include_router(api_router, prefix=API_VERSION_PREFIX)

    # Every request-time `Depends(get_settings)` must resolve to the same
    # settings this app was built with, not a fresh global cache lookup.
    app.dependency_overrides[get_settings] = lambda: resolved_settings

    if resolved_settings.desktop_mode and resolved_settings.desktop_web_root is not None:
        serve_web_build(app, resolved_settings.desktop_web_root, port=resolved_settings.app_port)
        # added last, so it is outermost: a request for another host reaches nothing else
        app.add_middleware(DesktopHostMiddleware, port=resolved_settings.app_port)

    return app
