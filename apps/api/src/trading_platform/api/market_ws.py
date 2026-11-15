"""``WS /api/v1/ws/market-data`` (M4.69-M4.72, M4.130-M4.131).

The spec names ``/ws/v1/market-data``; this project mounts every route under ``/api/v1`` (M1.5.4),
so the endpoint sits beside ``/api/v1/ws/system`` at ``/api/v1/ws/market-data``.

Same handshake rules as the system socket: session cookie required (refused with 1008 before any
upgrade otherwise), ``Origin`` allow-list, a session revoked while connected closes the socket at
the next heartbeat tick, no database session is held for the connection's lifetime.

Protocol (JSON text frames)::

    -> {"type":"subscribe","request_id":"...",
        "subscriptions":[{"instrument_id":"...","channels":["quote","trade","bar_1m"]}]}
    <- {"type":"subscription_ack","request_id":"...","accepted":[...],"rejected":[...]}
    -> {"type":"unsubscribe", ...}      <- {"type":"unsubscription_ack", ...}
    -> {"type":"ping"}                   <- {"type":"pong"}
    <- {"type":"hello","version":1}      first frame
    <- {"type":"heartbeat","server_time_ns":"..."}   the SERVER's heartbeat (not the provider's)
    <- {"type":"bar"|"quote"|"trade", ...}           events, see ``marketdata.bus``
    <- {"type":"error","code":"BAD_REQUEST","request_id":..., "message":"..."}

Live indicators (M6.130-M6.133) use the SAME socket, never a second one::

    -> {"type":"indicator_subscribe","chart_id":"...","instrument_id":"...","timeframe":"15m",
        "session_policy":"REGULAR_ONLY",
        "instances":[{"instance_id":"...","indicator_id":"rsi","parameters":{"length":14}}]}
    <- {"type":"indicator_subscription_ack", ... "accepted":[...],"rejected":[...]}
    -> {"type":"indicator_unsubscribe","chart_id":"...","instance_ids":[...]}  (no ids: the chart)
    <- {"type":"indicator_update", ...}      one value set for the newest bar
    <- {"type":"indicator_invalidate", ...}  an older bar changed: fetch from ``from_time_ns``
    <- {"type":"indicator_resync", ...}      state dropped (new build, unknown bar, lag): fetch

A browser can never choose a provider or URL: those keys are refused. A client that lags past
its bounded outbox is closed with 1013 (try again later) and reconnects to resync.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect, status

from trading_platform.api.dependencies import ClientInfo, get_client_info
from trading_platform.api.errors import ApiError
from trading_platform.api.routes.indicators import TIMEFRAME_SECONDS
from trading_platform.auth.dependencies import (
    AuthServiceScope,
    get_auth_service_scope,
    origin_is_allowed,
)
from trading_platform.core.config import Settings, get_settings, provider_credentials_present
from trading_platform.core.logging import LogEvent, log_event
from trading_platform.indicators.kernels import CompatibilityProfile, IndicatorSource
from trading_platform.indicators.live import (
    MAX_INSTANCES_PER_CLIENT,
    LiveIndicatorHub,
    LiveInstance,
)
from trading_platform.marketdata.bus import MarketDataBus, ProtocolError, heartbeat_envelope
from trading_platform.marketdata.enums import SessionPolicy
from trading_platform.marketdata.providers.policy import DeploymentMode, SourcePolicy
from trading_platform.marketdata.providers.resolver import MarketDataResolver, ResolverConfig
from trading_platform.marketdata.ws_resolver import (
    InstrumentSnapshot,
    PrefetchedResolver,
    load_instruments,
)

logger = logging.getLogger(__name__)

router = APIRouter()

PROTOCOL_VERSION = 1
MAX_FRAME_BYTES = 64 * 1024
OUTBOX_POLL_SECONDS = 0.05
DRAIN_BATCH = 200
ALPACA_CREDENTIALS = ("ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY")

InstrumentLoader = Callable[
    [WebSocket, list[uuid.UUID]], Awaitable[dict[uuid.UUID, InstrumentSnapshot]]
]


def get_market_bus(websocket: WebSocket) -> MarketDataBus:
    return websocket.app.state.market_data_bus  # type: ignore[no-any-return]


def _indicator_hub(websocket: WebSocket) -> LiveIndicatorHub | None:
    return getattr(websocket.app.state, "indicator_hub", None)  # type: ignore[no-any-return]


BUILD_CHECK_SECONDS = 30.0


class IndicatorRequestError(ValueError):
    """An indicator_subscribe the client got wrong: said to it, never half-applied."""


def _text(message: dict[str, Any], key: str, limit: int = 64) -> str:
    value = message.get(key)
    if not isinstance(value, str) or not value or len(value) > limit:
        raise IndicatorRequestError(f"`{key}` must be a short non-empty string")
    return value


def parse_indicator_subscribe(
    message: dict[str, Any],
) -> tuple[str, uuid.UUID, int, str, list[LiveInstance]]:
    chart_id = _text(message, "chart_id")
    try:
        instrument_id = uuid.UUID(_text(message, "instrument_id", 36))
    except ValueError as exc:
        raise IndicatorRequestError("`instrument_id` must be a UUID") from exc
    timeframe = message.get("timeframe")
    seconds = TIMEFRAME_SECONDS.get(timeframe) if isinstance(timeframe, str) else None
    if seconds is None:
        raise IndicatorRequestError(f"`timeframe` must be one of {sorted(TIMEFRAME_SECONDS)}")
    policy = message.get("session_policy", SessionPolicy.REGULAR_ONLY.value)
    if policy not in {p.value for p in SessionPolicy}:
        raise IndicatorRequestError("`session_policy` is not a known session policy")
    raw = message.get("instances")
    if not isinstance(raw, list) or not raw or len(raw) > MAX_INSTANCES_PER_CLIENT:
        raise IndicatorRequestError(
            f"`instances` must be a list of 1 to {MAX_INSTANCES_PER_CLIENT} instances"
        )
    instances: list[LiveInstance] = []
    for item in raw:
        if not isinstance(item, dict):
            raise IndicatorRequestError("every instance must be an object")
        parameters = item.get("parameters", {})
        if not isinstance(parameters, dict) or any(
            not isinstance(v, str | int | float | bool) and v is not None
            for v in parameters.values()
        ):
            raise IndicatorRequestError("`parameters` must be an object of plain values")
        # the same rule as the REST calculation: the price source may travel inside `parameters`
        # (the chart's layouts keep it there) when it is not given as its own field
        parameters = dict(parameters)
        raw_source = item.get("source") or parameters.pop("source", None)
        try:
            source = IndicatorSource(str(raw_source)) if raw_source else None
            profile = CompatibilityProfile(item.get("compatibility_profile", "PLATFORM_V1"))
        except ValueError as exc:
            raise IndicatorRequestError("unknown `source` or `compatibility_profile`") from exc
        instances.append(
            LiveInstance(
                _text(item, "instance_id"),
                _text(item, "indicator_id"),
                parameters,
                source,
                profile,
            )
        )
    return chart_id, instrument_id, seconds, str(policy), instances


async def _default_loader(
    websocket: WebSocket, instrument_ids: list[uuid.UUID]
) -> dict[uuid.UUID, InstrumentSnapshot]:
    async with websocket.app.state.session_factory() as session:
        return await load_instruments(session, instrument_ids)


def get_instrument_loader() -> InstrumentLoader:
    return _default_loader


def _resolver_for(snapshots: dict[uuid.UUID, InstrumentSnapshot]) -> PrefetchedResolver:
    policy = SourcePolicy()
    configured = all(provider_credentials_present(ALPACA_CREDENTIALS).values())
    return PrefetchedResolver(
        snapshots,
        MarketDataResolver(policy, ResolverConfig(alpaca_configured=configured)),
        deployment_mode=DeploymentMode.LOCAL_PERSONAL,
        policy=policy,
    )


async def _send(websocket: WebSocket, message: dict[str, Any]) -> None:
    await websocket.send_text(json.dumps(message, separators=(",", ":")))


def _error(code: str, message: str, request_id: object = None) -> dict[str, Any]:
    body: dict[str, Any] = {"type": "error", "code": code, "message": message}
    if isinstance(request_id, str):
        body["request_id"] = request_id
    return body


@router.websocket("/ws/market-data")
async def market_data_socket(
    websocket: WebSocket,
    scope: Annotated[AuthServiceScope, Depends(get_auth_service_scope)],
    settings: Annotated[Settings, Depends(get_settings)],
    client_info: Annotated[ClientInfo, Depends(get_client_info)],
    bus: Annotated[MarketDataBus, Depends(get_market_bus)],
    loader: Annotated[InstrumentLoader, Depends(get_instrument_loader)],
) -> None:
    if websocket.app.state.shutting_down:
        await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
        return
    if not origin_is_allowed(settings, client_info):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    token = websocket.cookies.get(settings.session.cookie_name)
    if not token:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    try:
        async with scope() as service:
            await service.authenticate(token)
    except ApiError:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await websocket.accept()
    websocket.app.state.ws_connections.add(websocket)
    client_id = uuid.uuid4().hex
    client = bus.connect(client_id)
    log_event(logger, logging.INFO, LogEvent.WS_CONNECTED, "market-data websocket connected")
    interval = settings.ws_heartbeat_interval_seconds
    send_lock = asyncio.Lock()  # the sender and receiver tasks share one socket

    async def send(message: dict[str, Any]) -> None:
        async with send_lock:
            await _send(websocket, message)

    hub = _indicator_hub(websocket)

    async def sender() -> None:
        last_heartbeat = time.monotonic()
        last_build_check = time.monotonic()
        while True:
            for envelope in client.drain(DRAIN_BATCH):
                await send(envelope)
            if hub is not None:
                for indicator_message in hub.drain(client_id, DRAIN_BATCH):
                    await send(indicator_message)
                if time.monotonic() - last_build_check >= BUILD_CHECK_SECONDS:
                    last_build_check = time.monotonic()
                    await hub.check_builds()
            if client.disconnect_requested:
                await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
                return
            if time.monotonic() - last_heartbeat >= interval:
                try:
                    async with scope() as service:
                        await service.authenticate(token, touch=False)
                except ApiError:
                    await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                    return
                await send(heartbeat_envelope(time.time_ns()))
                last_heartbeat = time.monotonic()
            await asyncio.sleep(OUTBOX_POLL_SECONDS)

    async def receiver() -> None:
        while True:
            raw = await websocket.receive_text()
            if len(raw.encode()) > MAX_FRAME_BYTES:
                await websocket.close(code=status.WS_1009_MESSAGE_TOO_BIG)
                return
            await _handle(raw)

    async def _handle_indicator(message: dict[str, Any], kind: str) -> None:
        if hub is None:
            await send(
                _error("UNAVAILABLE", "live indicators are not running", message.get("chart_id"))
            )
            return
        try:
            if kind == "indicator_unsubscribe":
                ids = message.get("instance_ids")
                if ids is not None and (
                    not isinstance(ids, list) or any(not isinstance(i, str) for i in ids)
                ):
                    raise IndicatorRequestError("`instance_ids` must be a list of strings")
                await send(hub.unsubscribe(client_id, _text(message, "chart_id"), ids))
                return
            chart_id, instrument_id, seconds, policy, instances = parse_indicator_subscribe(message)
        except IndicatorRequestError as exc:
            await send(_error("BAD_REQUEST", str(exc)))
            return
        await send(
            await hub.subscribe(client_id, chart_id, instrument_id, seconds, policy, instances)
        )

    async def _handle(raw: str) -> None:
        if raw.strip().lower() == "ping":
            await send({"type": "pong"})
            return
        try:
            message = json.loads(raw)
        except ValueError:
            await send(_error("BAD_REQUEST", "not valid JSON"))
            return
        if not isinstance(message, dict):
            await send(_error("BAD_REQUEST", "expected a JSON object"))
            return
        kind = message.get("type")
        if kind == "ping":
            await send({"type": "pong"})
            return
        if kind in ("indicator_subscribe", "indicator_unsubscribe"):
            await _handle_indicator(message, kind)
            return
        if kind not in ("subscribe", "unsubscribe"):
            await send(
                _error("UNKNOWN_TYPE", "unsupported message type", message.get("request_id"))
            )
            return
        try:
            _, entries = bus.parse_request(message, kind)
            if kind == "unsubscribe":
                await send(bus.unsubscribe(client_id, message))
                return
            snapshots = await loader(websocket, [instrument_id for instrument_id, _ in entries])
            await send(bus.subscribe(client_id, message, resolver=_resolver_for(snapshots)))
        except ProtocolError as exc:
            await send(_error("BAD_REQUEST", str(exc), message.get("request_id")))

    try:
        await send({"type": "hello", "version": PROTOCOL_VERSION, "client_id": client_id})
        tasks = [asyncio.create_task(sender()), asyncio.create_task(receiver())]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            task.result()  # surface a disconnect / error from whichever ended first
    except (WebSocketDisconnect, RuntimeError):
        pass  # the connection is over either way
    finally:
        bus.disconnect(client_id)  # releases every subscription this client held
        if hub is not None:
            hub.drop_client(client_id)  # and every indicator calculation only it was using
        websocket.app.state.ws_connections.discard(websocket)
        log_event(
            logger, logging.INFO, LogEvent.WS_DISCONNECTED, "market-data websocket disconnected"
        )
