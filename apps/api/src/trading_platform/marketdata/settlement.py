"""Bar settlement policy (M4.13).

``SETTLED_BY_POLICY`` means "we stop expecting late trades", NOT "the exchange guarantees this
bar". A revision that arrives after settlement is recorded as ``REVISED_AFTER_SETTLEMENT`` so
consumers can tell the bar changed under them.
"""

from __future__ import annotations

from trading_platform.marketdata.enums import BarSettlementState
from trading_platform.marketdata.models import NS_PER_SECOND

DEFAULT_SETTLE_AFTER_SECONDS = 90  # configurable initial policy for 1m U.S. bars


def settlement_state(
    bar_end_ns: int,
    now_ns: int,
    *,
    settle_after_seconds: int = DEFAULT_SETTLE_AFTER_SECONDS,
    revised_after_settlement: bool = False,
) -> BarSettlementState:
    if settle_after_seconds < 0:
        raise ValueError("settle_after_seconds must not be negative")
    settled = now_ns >= bar_end_ns + settle_after_seconds * NS_PER_SECOND
    if not settled:
        return BarSettlementState.PROVISIONAL
    return (
        BarSettlementState.REVISED_AFTER_SETTLEMENT
        if revised_after_settlement
        else BarSettlementState.SETTLED_BY_POLICY
    )
