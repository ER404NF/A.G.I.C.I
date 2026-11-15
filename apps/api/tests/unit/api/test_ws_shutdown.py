"""M1.40: `_close_websockets` closes every connection with 1001 and one
failure never stops the rest."""

from __future__ import annotations

from types import SimpleNamespace

from trading_platform.main import WS_CLOSE_GOING_AWAY, _close_websockets


class _Socket:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.closed_with: int | None = None

    async def close(self, code: int) -> None:
        self.closed_with = code
        if self.fail:
            raise RuntimeError("already closed")


async def test_every_socket_is_closed_going_away_even_if_one_raises() -> None:
    good_a, bad, good_b = _Socket(), _Socket(fail=True), _Socket()
    app = SimpleNamespace(state=SimpleNamespace(ws_connections={good_a, bad, good_b}))

    await _close_websockets(app)  # type: ignore[arg-type]

    assert WS_CLOSE_GOING_AWAY == 1001
    assert {s.closed_with for s in (good_a, bad, good_b)} == {1001}
    assert not app.state.ws_connections
