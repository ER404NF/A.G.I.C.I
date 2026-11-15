"""compare_tradingview.py: compare one indicator with a TradingView export (CLOSEOUT 06-07).

TradingView publishes no numeric test vectors, so the platform never claims to match it (M6.3:
do not claim TRADINGVIEW_V6_REFERENCE is bit-identical until a reference-vector run passes).
This script IS that run, for a person who has a TradingView chart: export the chart's data
("Export chart data..." in the chart menu) to CSV with the candles and the indicator's column,
then run

    cd apps/api && uv run python ../../scripts/compare_tradingview.py export.csv \
        --indicator rsi --param length=14 --column RSI

The CSV needs a time column (epoch seconds or ISO 8601), open, high, low, close, a volume column
when the indicator uses volume, and the column named by --column. The script calculates the
indicator from the exported candles with this platform's engine and prints how many points were
compared and the largest difference. TradingView exports values rounded to a few decimals, so
the default tolerance is 0.005; a stricter one proves more. Exit status 0 only when every
compared point is within the tolerance. Nothing is stored and nothing is sent anywhere.
"""

from __future__ import annotations

import argparse
import csv
import io
import sys
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from trading_platform.indicators.engine import compute
from trading_platform.indicators.registry import ALGORITHMS, BarColumns
from trading_platform.indicators.spec import IndicatorSpec


@dataclass(frozen=True)
class Comparison:
    compared: int
    skipped: int  # points where either side has no value (warm-up)
    largest_difference: float
    largest_at_row: int | None
    within_tolerance: bool


def _number(text: str) -> float | None:
    cleaned = text.strip().replace(",", "")
    if cleaned in ("", "NaN", "nan", "NA", "na", "n/a"):
        return None
    return float(cleaned)


def _column(rows: list[dict[str, str]], name: str, *, required: bool = True) -> list[float | None]:
    key = name.strip().lower()
    if rows and key not in rows[0]:
        if required:
            raise SystemExit(f"the CSV has no column named {name!r}; it has {sorted(rows[0])}")
        return [None] * len(rows)
    return [_number(row[key]) for row in rows]


def _parse_param(text: str) -> tuple[str, Any]:
    name, _, raw = text.partition("=")
    if not name or not _:
        raise SystemExit(f"--param must look like name=value, got {text!r}")
    for convert in (int, float):
        try:
            return name, convert(raw)
        except ValueError:
            continue
    return name, raw


def compare(
    csv_text: str,
    indicator_id: str,
    parameters: dict[str, Any],
    column: str,
    *,
    output: str | None = None,
    tolerance: float = 0.005,
) -> Comparison:
    definition = ALGORITHMS.get(indicator_id)
    if definition is None:
        raise SystemExit(f"unknown indicator {indicator_id!r}; known: {sorted(ALGORITHMS)}")
    reader = csv.DictReader(io.StringIO(csv_text))
    rows = [{k.strip().lower(): v for k, v in row.items() if k} for row in reader]
    if not rows:
        raise SystemExit("the CSV has no rows")
    times = [row["time"] for row in rows] if "time" in rows[0] else None
    if times is None:
        raise SystemExit("the CSV has no 'time' column")
    # the times are only checked to be in order: the engine works on the sequence
    try:
        stamps = [float(t) for t in times]
    except ValueError:
        stamps = [datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp() for t in times]
    if any(later <= earlier for earlier, later in zip(stamps, stamps[1:], strict=False)):
        raise SystemExit("the rows must be in strictly increasing time order")
    open_, high, low, close = (_column(rows, n) for n in ("open", "high", "low", "close"))
    volume = _column(rows, "volume", required=definition.needs_volume)
    if any(v is None for v in (*open_, *high, *low, *close)):
        raise SystemExit("open, high, low and close must have a value on every row")
    columns = BarColumns(
        open=[float(v) for v in open_ if v is not None],
        high=[float(v) for v in high if v is not None],
        low=[float(v) for v in low if v is not None],
        close=[float(v) for v in close if v is not None],
        volume=None if definition.needs_volume is False else [float(v or 0.0) for v in volume],
        anchors=None,
    )
    spec = IndicatorSpec(
        indicator_id, definition.version, parameters, None, 60, "ALL_PROVIDER", "RAW"
    )
    result = compute(spec, columns)
    name = output or definition.outputs[0]
    if name not in result.outputs:
        raise SystemExit(f"{indicator_id} has no output {name!r}; it has {sorted(result.outputs)}")
    ours = result.outputs[name].values
    theirs = _column(rows, column)
    compared = skipped = 0
    largest = 0.0
    at: int | None = None
    for index, (a, b) in enumerate(zip(ours, theirs, strict=True)):
        if a is None or b is None:
            skipped += 1
            continue
        compared += 1
        difference = abs(a - b)
        if difference > largest:
            largest, at = difference, index
    return Comparison(compared, skipped, largest, at, compared > 0 and largest <= tolerance)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("csv", help="the TradingView export")
    parser.add_argument("--indicator", required=True, help="this platform's indicator id, e.g. rsi")
    parser.add_argument("--param", action="append", default=[], help="name=value, repeatable")
    parser.add_argument(
        "--column", required=True, help="the CSV column holding TradingView's values"
    )
    parser.add_argument("--output", help="which output of the indicator (default: the first)")
    parser.add_argument("--tolerance", type=float, default=0.005)
    args = parser.parse_args(argv)
    with open(args.csv, encoding="utf-8-sig", newline="") as handle:
        text = handle.read()
    result = compare(
        text,
        args.indicator,
        dict(_parse_param(p) for p in args.param),
        args.column,
        output=args.output,
        tolerance=args.tolerance,
    )
    print(
        f"compared {result.compared} points ({result.skipped} skipped: no value on one side); "
        f"largest difference {result.largest_difference:.6f}"
        + (f" at row {result.largest_at_row}" if result.largest_at_row is not None else "")
        + f"; tolerance {args.tolerance}"
    )
    print("WITHIN TOLERANCE" if result.within_tolerance else "NOT WITHIN TOLERANCE")
    return 0 if result.within_tolerance else 1


if __name__ == "__main__":
    sys.exit(main())
