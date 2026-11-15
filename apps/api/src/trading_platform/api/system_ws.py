"""``WS /api/v1/ws/system`` (M1.14).

Source: spec/milestones/M01.md, M1.14 (WebSocket foundation).

Behaviour, per the spec's development-behaviour list:

* **Authenticated users only.** The handshake is refused (close code
  1008, which the ASGI server surfaces as an HTTP 403 before any
  upgrade) unless the opaque session cookie resolves to a live session
  for an active user. The same session lifecycle as HTTP applies: a
  session revoked or expired *while connected* closes the socket at the
  next heartbeat tick.
* **Origin check.** Browsers don't apply CORS to WebSockets, so a
  cross-site page could otherwise open this socket with the victim's
  cookies (cross-site WebSocket hijacking). ``SameSite=Strict`` is the
  first line of defence; an explicit ``Origin`` allow-list is the
  second.
* **Heartbeat + ping.** A ``system.heartbeat`` envelope every
  ``ws_heartbeat_interval_seconds``; a client ``{"type": "ping"}`` (or the
  bare text ``ping``) is answered with ``system.pong``.
* **Protocol version in the first message** — ``system.hello`` carries
  the envelope's ``version`` field (M1.14).
* **Clean disconnect** — client disconnects and server-side closes are
  both logged (``ws.disconnected``) and never raise out of the handler.

Liveness checks use ``authenticate(touch=False)``: a background tab's
heartbeat must not keep an otherwise-idle session alive past its idle
timeout (M1.8.6).

No DB session is held for the connection's lifetime: each check opens
and closes its own short-lived scope (``get_auth_service_scope``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Annotated

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect, status

from trading_platform.api.dependencies import ClientInfo, get_client_info, get_clock
from trading_platform.api.errors import ApiError
from trading_platform.api.user_events import UserEventHub, get_user_event_hub
from trading_platform.api.ws_envelope import (
    WSEnvelope,
    build_system_heartbeat_envelope,
    build_system_hello_envelope,
    build_system_pong_envelope,
    build_system_resync_envelope,
)
from trading_platform.auth.dependencies import (
    AuthServiceScope,
    get_auth_service_scope,
    origin_is_allowed,
)
from trading_platform.core.clock import Clock
from trading_platform.core.config import Settings, get_settings
from trading_platform.core.ids import new_id
from trading_platform.core.logging import LogEvent, log_event

logger = logging.getLogger(__name__)

router = APIRouter()


async def _send(websocket: WebSocket, envelope: WSEnvelope) -> None:
    await websocket.send_text(envelope.model_dump_json())


def _is_ping(raw: str) -> bool:
    if raw.strip().lower() == "ping":
        return True
    try:
        message = json.loads(raw)
    except ValueError:
        return False
    return isinstance(message, dict) and message.get("type") == "ping"


@router.websocket("/ws/system")
async def system_socket(
    websocket: WebSocket,
    scope: Annotated[AuthServiceScope, Depends(get_auth_service_scope)],
    settings: Annotated[Settings, Depends(get_settings)],
    clock: Annotated[Clock, Depends(get_clock)],
    client: Annotated[ClientInfo, Depends(get_client_info)],
    hub: Annotated[UserEventHub, Depends(get_user_event_hub)],
) -> None:
    if websocket.app.state.shutting_down:
        # M1.40 "stop accepting new app-level work".
        await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
        return

    if not origin_is_allowed(settings, client):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    token = websocket.cookies.get(settings.session.cookie_name)
    if not token:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    try:
        async with scope() as service:
            session = await service.authenticate(token)
    except ApiError:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await websocket.accept()
    websocket.app.state.ws_connections.add(websocket)
    connection_id = new_id()
    subscription = hub.subscribe(session.user.id)
    send_lock = asyncio.Lock()  # the sender and receiver tasks share one socket
    log_event(logger, logging.INFO, LogEvent.WS_CONNECTED, "system websocket connected")

    async def send(envelope: WSEnvelope) -> None:
        async with send_lock:
            await _send(websocket, envelope)

    interval = settings.ws_heartbeat_interval_seconds

    async def sender() -> None:
        last_heartbeat = time.monotonic()
        while True:
            remaining = interval - (time.monotonic() - last_heartbeat)
            if remaining <= 0:
                # Heartbeat tick: re-validate the session (read-only) so a
                # logout/expiry elsewhere ends this connection too.
                try:
                    async with scope() as service:
                        await service.authenticate(token, touch=False)
                except ApiError:
                    await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                    return
                await send(
                    build_system_heartbeat_envelope(
                        connection_id=connection_id, occurred_at=clock.now()
                    )
                )
                last_heartbeat = time.monotonic()
                continue
            try:
                event = await asyncio.wait_for(subscription.next(), timeout=remaining)
            except TimeoutError:
                continue
            # None means this socket fell behind its bounded queue: tell it to refetch.
            await send(event or build_system_resync_envelope(occurred_at=clock.now()))

    async def receiver() -> None:
        while True:
            raw = await websocket.receive_text()
            if _is_ping(raw):
                await send(
                    build_system_pong_envelope(connection_id=connection_id, occurred_at=clock.now())
                )

    try:
        await send(
            build_system_hello_envelope(connection_id=connection_id, occurred_at=clock.now())
        )
        tasks = [asyncio.create_task(sender()), asyncio.create_task(receiver())]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            task.result()  # surface a disconnect / error from whichever ended first
    except (WebSocketDisconnect, RuntimeError):
        # RuntimeError: a send raced a server-side close (e.g. shutdown's
        # 1001) — the connection is over either way.
        pass
    finally:
        subscription.close()
        websocket.app.state.ws_connections.discard(websocket)
        log_event(logger, logging.INFO, LogEvent.WS_DISCONNECTED, "system websocket disconnected")
