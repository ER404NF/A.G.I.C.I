"""The TradingView comparison tool (CLOSEOUT 06-07): the platform never claims to match TradingView,
this tool is the run that can show it. Tested here against exports made by the platform's own engine
and by hand, never against invented TradingView values."""

from __future__ import annotations

import importlib.util
import random
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[5] / "scripts" / "compare_tradingview.py"
_spec = importlib.util.spec_from_file_location("compare_tradingview", SCRIPT)
assert _spec is not None and _spec.loader is not None
tool: Any = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = tool  # dataclasses look the module up by name
_spec.loader.exec_module(tool)

Row = tuple[int, float, float, float, float, float]


def candles(count: int = 120) -> list[Row]:
    rng = random.Random(5)
    price = 100.0
    rows: list[Row] = []
    for i in range(count):
        opened = price
        price = max(1.0, price + rng.uniform(-1.5, 1.5))
        rows.append(
            (
                1_700_000_000 + 60 * i,
                opened,
                max(opened, price) + 0.3,
                min(opened, price) - 0.3,
                price,
                float(rng.randint(100, 900)),
            )
        )
    return rows


def csv_of(rows: list[Row], extra: list[float | None], name: str = "RSI") -> str:
    lines = [f"time,open,high,low,close,Volume,{name}"]
    for row, value in zip(rows, extra, strict=True):
        lines.append(",".join(str(v) for v in row) + "," + ("" if value is None else repr(value)))
    return "\n".join(lines)


def ours(rows: list[Row], indicator: str, **params: object) -> list[float | None]:
    from trading_platform.indicators.engine import compute
    from trading_platform.indicators.registry import BarColumns
    from trading_platform.indicators.spec import IndicatorSpec

    columns = BarColumns(
        open=[r[1] for r in rows],
        high=[r[2] for r in rows],
        low=[r[3] for r in rows],
        close=[r[4] for r in rows],
        volume=[r[5] for r in rows],
    )
    spec = IndicatorSpec(indicator, "1", params, None, 60, "ALL_PROVIDER", "RAW")  # type: ignore[arg-type]
    result = compute(spec, columns)
    return result.outputs[next(iter(result.outputs))].values


def test_an_export_that_matches_is_within_tolerance_and_warm_up_is_skipped() -> None:
    rows = candles()
    values = ours(rows, "rsi", length=14)
    result = tool.compare(csv_of(rows, values), "rsi", {"length": 14}, "RSI", tolerance=1e-9)
    assert result.within_tolerance and result.largest_difference == 0.0
    warm = sum(v is None for v in values)
    assert result.skipped == warm and result.compared == len(rows) - warm


def test_values_rounded_to_two_decimals_pass_the_default_tolerance_only() -> None:
    rows = candles()
    rounded = [None if v is None else round(v, 2) for v in ours(rows, "rsi", length=14)]
    text = csv_of(rows, rounded)
    assert tool.compare(text, "rsi", {"length": 14}, "RSI").within_tolerance
    assert not tool.compare(text, "rsi", {"length": 14}, "RSI", tolerance=1e-6).within_tolerance


def test_a_different_calculation_is_reported_with_where_it_differs_most() -> None:
    rows = candles()
    other = ours(rows, "rsi", length=21)  # the export is RSI(21) but RSI(14) is compared
    result = tool.compare(csv_of(rows, other), "rsi", {"length": 14}, "RSI")
    assert not result.within_tolerance and result.largest_difference > 0.005
    assert result.largest_at_row is not None and 0 <= result.largest_at_row < len(rows)


def test_nothing_to_compare_is_not_a_pass() -> None:
    rows = candles(10)  # RSI(14) has no value yet anywhere
    result = tool.compare(csv_of(rows, [None] * 10), "rsi", {"length": 14}, "RSI")
    assert result.compared == 0 and not result.within_tolerance


def test_the_first_output_of_a_multi_output_indicator_and_a_volume_indicator_compare() -> None:
    rows = candles()
    macd = ours(rows, "macd")
    assert tool.compare(csv_of(rows, macd, "MACD"), "macd", {}, "MACD").within_tolerance
    obv = ours(rows, "obv")
    assert tool.compare(csv_of(rows, obv, "OBV"), "obv", {}, "OBV").within_tolerance


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("time,open,high,low,close\n", "no rows"),
        ("open,high,low,close,RSI\n1,1,1,1,1\n", "no 'time' column"),
        ("time,open,high,low,RSI\n1,1,1,1,1\n", "no column named 'close'"),
        ("time,open,high,low,close,RSI\n2,1,1,1,1,1\n1,1,1,1,1,1\n", "increasing time"),
        ("time,open,high,low,close,RSI\n1,1,1,1,1,1\n1,1,1,1,1,1\n", "increasing time"),
        ("time,open,high,low,close,RSI\n1,,1,1,1,1\n", "must have a value on every row"),
    ],
)
def test_a_bad_export_is_explained_not_guessed_at(text: str, message: str) -> None:
    with pytest.raises(SystemExit, match=message):
        tool.compare(text, "rsi", {"length": 14}, "RSI")


def test_unknown_indicator_output_and_column_are_named() -> None:
    rows = candles()
    text = csv_of(rows, [1.0] * len(rows))
    with pytest.raises(SystemExit, match="unknown indicator"):
        tool.compare(text, "hma", {}, "RSI")
    with pytest.raises(SystemExit, match="has no output 'nope'"):
        tool.compare(text, "rsi", {}, "RSI", output="nope")
    with pytest.raises(SystemExit, match="no column named 'Nope'"):
        tool.compare(text, "rsi", {}, "Nope")


def test_iso_times_and_the_command_line_work(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = candles(60)
    lines = csv_of(rows, ours(rows, "sma", length=5), "MA").split("\n")
    iso = [lines[0]]
    for line in lines[1:]:
        head, _, rest = line.partition(",")
        stamp = datetime.fromtimestamp(int(head), tz=UTC).isoformat().replace("+00:00", "Z")
        iso.append(f"{stamp},{rest}")
    path = tmp_path / "export.csv"
    path.write_text("\n".join(iso), encoding="utf-8-sig")
    assert (
        tool.main([str(path), "--indicator", "sma", "--param", "length=5", "--column", "MA"]) == 0
    )
    assert "WITHIN TOLERANCE" in capsys.readouterr().out
    assert (
        tool.main([str(path), "--indicator", "sma", "--param", "length=6", "--column", "MA"]) == 1
    )
    assert "NOT WITHIN TOLERANCE" in capsys.readouterr().out


def test_params_are_numbers_when_they_look_like_numbers() -> None:
    assert tool._parse_param("length=14") == ("length", 14)
    assert tool._parse_param("mult=2.5") == ("mult", 2.5)
    assert tool._parse_param("anchor=WEEK") == ("anchor", "WEEK")
    with pytest.raises(SystemExit):
        tool._parse_param("length")
