"""Live-subscription budget (M4.16, M4.17): SAVED != STREAMED.

A provider allows only a handful of live symbols (Alpaca IEX: 30, with an application ceiling of
28 to keep a margin), while M3 watchlists may hold thousands of instruments. This module decides,
purely and deterministically, which symbols are streamed. Everything that does not fit is
``snapshot_only``: it keeps refreshing through batched latest snapshots and shows its own update
time. Nothing here talks to a provider.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import IntEnum


class StreamPriority(IntEnum):
    ACTIVE_CHART = 0  # P0
    PAPER_ORDER_RELEVANT = 1  # P1 (reserved)
    VISIBLE_WATCHLIST = 2  # P2
    AI_ACTIVE_ANALYSIS = 3  # P3
    BACKGROUND_WATCHLIST = 4  # P4


@dataclass(frozen=True)
class SubscriptionPlan:
    streamed: frozenset[str]
    snapshot_only: tuple[str, ...]  # ordered by priority, then request order
    to_subscribe: frozenset[str]
    to_unsubscribe: frozenset[str]


@dataclass
class SubscriptionBudget:
    provider_max: int = 30
    app_max: int = 28
    _wanted: dict[str, tuple[StreamPriority, int]] = field(default_factory=dict)
    _streamed: frozenset[str] = frozenset()
    _order: int = 0

    def __post_init__(self) -> None:
        if not 1 <= self.app_max <= self.provider_max:
            raise ValueError("app_max must be between 1 and the provider limit")

    def want(self, symbol: str, priority: StreamPriority) -> None:
        """Ask for a live stream; a symbol keeps its best (lowest-number) priority."""

        current = self._wanted.get(symbol)
        if current is None:
            self._order += 1
            self._wanted[symbol] = (priority, self._order)
        elif priority < current[0]:
            self._wanted[symbol] = (priority, current[1])

    def release(self, symbol: str) -> None:
        self._wanted.pop(symbol, None)

    def replace_all(self, wants: Mapping[str, StreamPriority]) -> None:
        """Set the whole desired set at once (e.g. after the visible watchlist changed).
        Symbols that stay wanted keep their request order; the rest are dropped."""

        previous = self._wanted
        self._wanted = {}
        for symbol, priority in wants.items():
            if symbol in previous:
                self._wanted[symbol] = (priority, previous[symbol][1])
            else:
                self._order += 1
                self._wanted[symbol] = (priority, self._order)

    def plan(self) -> SubscriptionPlan:
        ranked = sorted(self._wanted.items(), key=lambda item: (item[1][0], item[1][1]))
        streamed = frozenset(symbol for symbol, _ in ranked[: self.app_max])
        return SubscriptionPlan(
            streamed=streamed,
            snapshot_only=tuple(symbol for symbol, _ in ranked[self.app_max :]),
            to_subscribe=streamed - self._streamed,
            to_unsubscribe=self._streamed - streamed,
        )

    def commit(self, plan: SubscriptionPlan) -> None:
        """Record that the provider now streams ``plan.streamed`` (after the subscribe call
        succeeded), so the next plan is a minimal diff."""

        self._streamed = plan.streamed

    def apply(self, wants: Iterable[tuple[str, StreamPriority]]) -> SubscriptionPlan:
        for symbol, priority in wants:
            self.want(symbol, priority)
        return self.plan()
