"""How the export writes a record (M9.42 step 39): plain JSON, UTC, and bytes that depend only on
the data."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from enum import Enum, StrEnum

import pytest

from trading_platform.news.pit_export import ExportError, dataset_hash, jsonable, line


class Colour(StrEnum):
    RED = "RED"


class Shade(Enum):
    DARK = 2


def test_times_are_written_in_utc_whatever_zone_they_came_in() -> None:
    istanbul = datetime(2026, 10, 19, 15, 0, tzinfo=timezone(timedelta(hours=3)))
    assert jsonable(istanbul) == "2026-10-19T12:00:00+00:00"
    exact = datetime(2026, 10, 19, 12, 0, 0, 5, tzinfo=UTC)
    assert jsonable(exact) == "2026-10-19T12:00:00.000005+00:00"


def test_a_time_with_no_zone_cannot_be_exported() -> None:
    with pytest.raises(ExportError, match="naive"):
        jsonable(datetime(2026, 10, 19, 12, 0))  # noqa: DTZ001


def test_ids_decimals_dates_and_enums_become_plain_strings() -> None:
    ident = uuid.UUID(int=7)
    assert jsonable(ident) == str(ident)
    assert jsonable(Decimal("1.50")) == "1.50"
    assert jsonable(date(2026, 10, 19)) == "2026-10-19"
    assert jsonable(Colour.RED) == "RED"
    assert jsonable(Shade.DARK) == 2 and type(jsonable(Shade.DARK)) is int
    assert jsonable({"id": ident, "when": [date(2026, 1, 2)], "n": 3, "none": None}) == {
        "id": str(ident),
        "when": ["2026-01-02"],
        "n": 3,
        "none": None,
    }


def test_a_set_is_written_in_a_fixed_order() -> None:
    assert jsonable({"b", "c", "a"}) == ["a", "b", "c"]
    assert jsonable(frozenset({3, 1, 2})) == [1, 2, 3]
    assert jsonable(("x", "y")) == ["x", "y"]


def test_a_record_is_one_line_with_sorted_keys_no_spaces_and_only_ascii() -> None:
    record = {"b": 1, "a": "\u0131", "c": {"z": 1, "y": 2}}
    assert line(record) == b'{"a":"\\u0131","b":1,"c":{"y":2,"z":1}}\n'


def test_the_same_record_in_another_key_order_is_the_same_bytes() -> None:
    assert line({"a": 1, "b": 2}) == line({"b": 2, "a": 1})


def test_a_record_with_times_and_ids_is_one_line() -> None:
    data = line({"at": datetime(2026, 10, 19, 12, 0, tzinfo=UTC), "id": uuid.UUID(int=1)})
    assert data.count(b"\n") == 1 and data.endswith(b"\n")
    assert data == (
        b'{"at":"2026-10-19T12:00:00+00:00","id":"00000000-0000-0000-0000-000000000001"}\n'
    )


def test_the_dataset_hash_depends_on_names_and_hashes_not_on_their_order() -> None:
    one = {"a.jsonl": {"sha256": "1"}, "b.jsonl": {"sha256": "2"}}
    swapped = {"b.jsonl": {"sha256": "2"}, "a.jsonl": {"sha256": "1"}}
    assert dataset_hash(one) == dataset_hash(swapped)
    other = {"a.jsonl": {"sha256": "1"}, "b.jsonl": {"sha256": "3"}}
    assert dataset_hash(one) != dataset_hash(other)
    exchanged = {"a.jsonl": {"sha256": "2"}, "b.jsonl": {"sha256": "1"}}
    assert dataset_hash(one) != dataset_hash(exchanged)
