"""Per-user event fan-out for the authenticated system WebSocket (M7.87).

One hub per process (single-process, like the login limiter). A connection subscribes with the user
it authenticated as; a publisher addresses a USER, so one user's drawing change can never reach
another user's socket. The queue per connection is bounded: a client that cannot keep up is not
buffered without limit, it is told to resync (refetch) instead, which is always correct.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import deque

from starlette.requests import HTTPConnection

from trading_platform.api.ws_envelope import WSEnvelope

MAX_QUEUED_EVENTS = 100


class UserSubscription:
    def __init__(self, hub: UserEventHub, user_id: uuid.UUID) -> None:
        self._hub = hub
        self.user_id = user_id
        self._queue: deque[WSEnvelope] = deque()
        self._wake = asyncio.Event()
        self._overflowed = False

    def offer(self, envelope: WSEnvelope) -> None:
        if len(self._queue) >= MAX_QUEUED_EVENTS:
            self._queue.clear()
            self._overflowed = True
        else:
            self._queue.append(envelope)
        self._wake.set()

    async def next(self) -> WSEnvelope | None:
        """The next event, or ``None`` meaning "you missed some: resync"."""

        while True:
            if self._overflowed:
                self._overflowed = False
                return None
            if self._queue:
                return self._queue.popleft()
            self._wake.clear()
            await self._wake.wait()

    def close(self) -> None:
        self._hub.unsubscribe(self)


class UserEventHub:
    def __init__(self) -> None:
        self._subscriptions: dict[uuid.UUID, set[UserSubscription]] = {}

    def subscribe(self, user_id: uuid.UUID) -> UserSubscription:
        subscription = UserSubscription(self, user_id)
        self._subscriptions.setdefault(user_id, set()).add(subscription)
        return subscription

    def unsubscribe(self, subscription: UserSubscription) -> None:
        held = self._subscriptions.get(subscription.user_id)
        if held is None:
            return
        held.discard(subscription)
        if not held:
            del self._subscriptions[subscription.user_id]

    def publish(self, user_id: uuid.UUID, envelope: WSEnvelope) -> int:
        """Deliver to every open socket of ``user_id``; returns how many were addressed."""

        targets = list(self._subscriptions.get(user_id, ()))
        for subscription in targets:
            subscription.offer(envelope)
        return len(targets)

    def publish_all(self, envelope: WSEnvelope) -> int:
        """Deliver to every open socket of every user; returns how many were addressed. For what is
        not one user's (a new market event: the one owner, and any future user, may see it)."""

        targets = [s for held in self._subscriptions.values() for s in held]
        for subscription in targets:
            subscription.offer(envelope)
        return len(targets)

    def subscriber_count(self, user_id: uuid.UUID) -> int:
        return len(self._subscriptions.get(user_id, ()))


def get_user_event_hub(connection: HTTPConnection) -> UserEventHub:
    return connection.app.state.user_event_hub  # type: ignore[no-any-return]


__all__ = ["MAX_QUEUED_EVENTS", "UserEventHub", "UserSubscription", "get_user_event_hub"]
