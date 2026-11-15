"""Coinbase public WebSocket primitives (M0.18.2-M0.18.4).

As with the Alpaca adapter, the live socket I/O loop itself is not
implemented here (no credentials/network needed for public data, but
still no async runtime to drive it yet — that's M1 territory); what
M0.18 actually requires — the subscribe message and sequence-gap
detection — is implemented as pure, unit-tested logic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

WS_URL = "wss://ws-feed.exchange.coinbase.com"
SANDBOX_WS_URL = "wss://ws-feed-public.sandbox.exchange.coinbase.com"

SequenceCheckResult = Literal["OK", "GAP", "DUPLICATE_OR_STALE"]


def build_subscribe_message(product_ids: list[str], channels: list[str]) -> dict:
    """M0.18.4 subscribe message, e.g. product_ids=["BTC-USD"], channels=["ticker","heartbeat"]."""
    if not product_ids:
        raise ValueError("product_ids must not be empty")
    if not channels:
        raise ValueError("channels must not be empty")
    return {"type": "subscribe", "product_ids": list(product_ids), "channels": list(channels)}


@dataclass
class SequenceGapDetector:
    """Detects order-book sequence gaps per product (M0.18.4).

    Coinbase's own documentation warns that sequence gaps can occur; a
    gap means the local order-book state is now unreliable and must be
    reconstructed from a fresh snapshot (`reset`), not silently trusted.
    """

    _last_sequence: dict[str, int] = field(default_factory=dict)

    def observe(self, product_id: str, sequence: int) -> SequenceCheckResult:
        last = self._last_sequence.get(product_id)
        if last is None:
            self._last_sequence[product_id] = sequence
            return "OK"
        if sequence <= last:
            return "DUPLICATE_OR_STALE"
        self._last_sequence[product_id] = sequence
        return "OK" if sequence == last + 1 else "GAP"

    def reset(self, product_id: str) -> None:
        """Call after re-fetching a fresh snapshot to resume tracking from it."""
        self._last_sequence.pop(product_id, None)
