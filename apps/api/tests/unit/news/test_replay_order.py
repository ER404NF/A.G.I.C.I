"""The order of the replay stream is a total order: time, then kind, then id (M9.28)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from trading_platform.news.replay import RANK, Entry, Kind, Position

T = datetime(2027, 6, 1, tzinfo=UTC)
EVENT = uuid.UUID(int=1)


def entry(kind: Kind, ref: str, at: datetime = T) -> Entry:
    return Entry(kind, at, ref, EVENT)


def test_time_comes_first_then_kind_then_id() -> None:
    shuffled = [
        entry(Kind.LINK_RETRACTED, "a"),
        entry(Kind.EVENT_KNOWN, "z"),
        entry(Kind.LINK_ADDED, "m"),
        entry(Kind.EVENT_KNOWN, "b", T + timedelta(seconds=1)),
        entry(Kind.EVENT_UPDATED, "q"),
        entry(Kind.EVENT_KNOWN, "a"),
    ]
    ordered = sorted(shuffled, key=lambda e: e.order)
    assert [(e.kind.value, e.ref) for e in ordered] == [
        ("EVENT_KNOWN", "a"),
        ("EVENT_KNOWN", "z"),
        ("EVENT_UPDATED", "q"),
        ("LINK_ADDED", "m"),
        ("LINK_RETRACTED", "a"),  # its id sorts first, but a later kind never jumps ahead
        ("EVENT_KNOWN", "b"),  # a later instant is after every kind of an earlier one
    ]


def test_kinds_rank_known_updated_added_retracted_and_a_position_follows_the_same_order() -> None:
    assert [RANK[k] for k in Kind] == [0, 1, 2, 3]
    assert entry(Kind.LINK_ADDED, "x").position == Position(T, 2, "x")
    positions = [entry(k, "id").position for k in Kind]
    assert positions == sorted(positions, key=lambda p: (p.at, p.rank, p.ref))
