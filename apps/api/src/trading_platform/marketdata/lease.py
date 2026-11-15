"""Single-owner lease for the live provider streams (M4.67).

Only ONE process may own the provider WebSockets (a second one would double the subscriptions,
burn the provider's symbol budget and duplicate every write). The lease is a PostgreSQL SESSION
advisory lock held on a DEDICATED connection for as long as the owner lives:

* ``acquire()`` is non-blocking (``pg_try_advisory_lock``): False means someone else owns it, and
  the caller simply does not start a stream (the HTTP API keeps working);
* the lock belongs to the connection, so if the owning process dies the database releases it and
  another process can take over: no stale lease to clean up, no timer to tune;
* ``release()`` unlocks and returns the connection.
"""

from __future__ import annotations

import contextlib
import hashlib

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

LEASE_NAME = "market_data_live_manager"


def lease_key(name: str = LEASE_NAME) -> int:
    """A stable signed 64-bit key derived from the lease name (same in every process)."""

    digest = hashlib.sha256(name.encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


class LiveManagerLease:
    def __init__(self, engine: AsyncEngine, name: str = LEASE_NAME) -> None:
        self._engine = engine
        self._key = lease_key(name)
        self._connection: AsyncConnection | None = None

    @property
    def held(self) -> bool:
        return self._connection is not None

    async def acquire(self) -> bool:
        if self._connection is not None:
            return True  # already ours
        connection = await self._engine.connect()
        try:
            got = (
                await connection.execute(
                    text("SELECT pg_try_advisory_lock(:key)"), {"key": self._key}
                )
            ).scalar_one()
        except BaseException:
            await connection.close()
            raise
        if not got:
            await connection.close()
            return False
        self._connection = connection
        return True

    async def is_still_held(self) -> bool:
        """True while OUR connection is alive and still holds the lock (call it periodically:
        a dropped connection means the lease is gone and the stream must stop)."""

        if self._connection is None:
            return False
        try:
            row = (
                await self._connection.execute(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
                        "AND objsubid = 1 AND pid = pg_backend_pid() "
                        "AND ((classid::bigint << 32) | objid::bigint) = :key"
                    ),
                    {"key": self._key},
                )
            ).scalar_one()
        except Exception:  # noqa: BLE001 - a broken connection is a lost lease
            await self._discard()
            return False
        return bool(row)

    async def release(self) -> None:
        connection, self._connection = self._connection, None
        if connection is None:
            return
        try:
            await connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": self._key})
        except Exception:
            # the unlock could not run (the connection broke, or a query on it was cancelled): the
            # lock must not outlive us inside a pooled connection, so the connection is discarded;
            # closing the real database session is what releases a session advisory lock
            with contextlib.suppress(Exception):
                await connection.invalidate()
            return
        await connection.close()

    async def _discard(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            # INVALIDATE, never return to the pool: a pooled connection would keep the session
            # lock alive, so a lost lease could never be taken over
            with contextlib.suppress(Exception):
                await connection.invalidate()
