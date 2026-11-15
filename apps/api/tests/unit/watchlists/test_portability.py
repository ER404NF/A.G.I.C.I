"""Import/export formats: CSV formula-injection defence and defensive parsing (M3.12.9)."""

from __future__ import annotations

import csv
import io
import json
import uuid

import pytest

from trading_platform.watchlists import portability as p

ID = uuid.UUID(int=7)


def _export_list(name: str = "US Market", **overrides: object) -> p.ExportList:
    fields: dict[str, object] = {
        "position": 1,
        "instrument_id": ID,
        "symbol": "AAPL",
        "name": "Apple Inc.",
        "market_mic": "XNAS",
        "instrument_type": "EQUITY_COMMON",
        "cusip": "037833100",
        "sec_cik": "0000320193",
        "note": None,
    }
    fields.update(overrides)
    return p.ExportList(name=name, items=(p.ExportItem(**fields),))  # type: ignore[arg-type]


@pytest.mark.parametrize("value", ["=1+1", "+cmd", "-2+3", "@SUM(A1)", "\tx", "\rx"])
def test_formula_prefixes_are_neutralised(value: str) -> None:
    assert p.csv_safe(value) == "'" + value


@pytest.mark.parametrize("value", ["AAPL", "Apple Inc.", "", None, "a=b", "BTC-USD"])
def test_ordinary_values_are_untouched(value: str | None) -> None:
    assert p.csv_safe(value) == ("" if value is None else value)


def test_unescape_only_reverses_our_own_guard() -> None:
    assert p.unescape_csv_cell("'=1+1") == "=1+1"
    assert p.unescape_csv_cell("'quoted") == "'quoted"  # not a guard: left alone
    assert p.unescape_csv_cell("plain") == "plain"


def test_csv_export_header_and_injection_are_safe() -> None:
    text = p.export_csv([_export_list(name='=HYPERLINK("http://evil")', note="@steal")])
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == p.CSV_COLUMNS
    assert rows[1][0] == '\'=HYPERLINK("http://evil")'
    assert rows[1][-1] == "'@steal"
    assert all(not cell.startswith(("=", "+", "@")) for cell in rows[1])


def test_json_export_carries_uuid_and_human_recoverable_fields() -> None:
    document = p.export_json([_export_list()], "2026-09-21T09:00:00+00:00")
    assert document["schema_version"] == 1
    item = document["watchlists"][0]["items"][0]
    assert item["instrument_id"] == str(ID)
    assert item["symbol"] == "AAPL" and item["market_mic"] == "XNAS"
    assert item["external_identifiers"] == {"cusip": "037833100", "sec_cik": "0000320193"}


def test_csv_round_trips_including_guarded_cells() -> None:
    lists = [_export_list(name="=weird list", note="-note")]
    parsed = p.parse_csv_import(p.export_csv(lists).encode())
    assert [wl.name for wl in parsed] == ["=weird list"]
    item = parsed[0].items[0]
    assert item.note == "-note"
    assert (item.instrument_id, item.symbol, item.market_mic) == (ID, "AAPL", "XNAS")
    assert item.cusip == "037833100" and item.sec_cik == "0000320193"


def test_json_round_trips() -> None:
    document = p.export_json([_export_list()], "now")
    parsed = p.parse_json_import(json.dumps(document).encode())
    assert parsed[0].name == "US Market"
    assert parsed[0].items[0].sec_cik == "0000320193"


def test_csv_groups_rows_by_list_name() -> None:
    raw = b"watchlist_name,symbol,market_mic\nA,AAPL,XNAS\nB,MSFT,XNAS\nA,IBM,XNYS\n"
    parsed = p.parse_csv_import(raw)
    assert [(wl.name, [i.symbol for i in wl.items]) for wl in parsed] == [
        ("A", ["AAPL", "IBM"]),
        ("B", ["MSFT"]),
    ]
    assert parsed[0].items[1].row == 4  # 1-based file row, header is row 1


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"not json",
        b"[]",
        b'{"schema_version": 2, "watchlists": []}',
        b'{"schema_version": 1}',
        b'{"schema_version": 1, "watchlists": [{"items": []}]}',
        b'{"schema_version": 1, "watchlists": [{"name": "x", "items": "no"}]}',
        b'{"schema_version": 1, "watchlists": [{"name": "x", "items": [1]}]}',
        b'{"schema_version": 1, "watchlists": [{"name": "x",'
        b' "items": [{"instrument_id": "nope"}]}]}',
        b"\xff\xfe\xfa",
    ],
)
def test_bad_json_is_rejected(raw: bytes) -> None:
    with pytest.raises(p.ImportFormatError):
        p.parse_json_import(raw)


@pytest.mark.parametrize(
    "raw",
    [
        b"symbol,market_mic\nAAPL,XNAS\n",  # no watchlist_name
        b"watchlist_name,surprise\nA,1\n",  # unknown column
        b"watchlist_name,symbol\n,AAPL\n",  # blank list name
        b"watchlist_name,instrument_id\nA,not-a-uuid\n",
    ],
)
def test_bad_csv_is_rejected(raw: bytes) -> None:
    with pytest.raises(p.ImportFormatError):
        p.parse_csv_import(raw)


def test_size_and_item_caps(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(p.ImportFormatError):
        p.parse_json_import(b" " * (p.MAX_IMPORT_BYTES + 1))
    monkeypatch.setattr(p, "MAX_IMPORT_ITEMS", 2)
    rows = "watchlist_name,symbol\n" + "A,X\n" * 3
    with pytest.raises(p.ImportFormatError):
        p.parse_csv_import(rows.encode())
    doc = {"schema_version": 1, "watchlists": [{"name": "A", "items": [{}, {}, {}]}]}
    with pytest.raises(p.ImportFormatError):
        p.parse_json_import(json.dumps(doc).encode())
