"""M06 doctor: exact report shape plus failure-sensitive behavioral probes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from trading_platform import cli
from trading_platform.indicators import doctor
from trading_platform.indicators.doctor import Check, Context, State


class ColumnsSession:
    async def execute(self, statement: Any) -> list[tuple[str, str]]:
        del statement
        return [
            (table, column)
            for table, columns in doctor._LAYOUT_COLUMNS.items()  # noqa: SLF001
            for column in columns
        ]


def context(root: Path | None = None) -> Context:
    return Context(ColumnsSession(), root or doctor.find_repository_root())  # type: ignore[arg-type]


async def test_report_has_the_24_spec_lines_and_only_tradingview_warns() -> None:
    checks = await doctor.run_doctor(context())
    assert [check.name for check in checks] == [
        "indicator registry",
        "indicator engine version",
        "PLATFORM_V1 compatibility profile",
        "source transforms",
        "SMA/EMA/WMA/RMA",
        "RSI",
        "MACD",
        "Bollinger Bands population stddev",
        "ATR",
        "Stochastic",
        "VWAP",
        "DMI/ADX",
        "ROC",
        "OBV",
        "VWMA optional",
        "NATR optional",
        "batch/incremental parity suite",
        "revision planner",
        "gap-quality propagation",
        "layout schema/API",
        "M5 indicator renderer bridge",
        "indicator app-WS protocol",
        "TA-Lib reference environment configured",
        "TradingView parity report current",
    ]
    assert [check.name for check in checks if check.state is State.WARN] == [
        "TradingView parity report current"
    ]
    assert all(check.state is not State.FAIL and check.detail for check in checks)
    assert doctor.exit_code(checks) == 0


def test_registry_gate_detects_a_missing_definition(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor, "ALGORITHMS", {})
    result = doctor.check_indicator_registry(context())
    assert result.state is State.FAIL and "ids=" in result.detail


def test_formula_gate_detects_a_wrong_rsi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor.kernels, "rsi", lambda values, n: [None] * len(values))
    result = doctor.check_rsi(context())
    assert result.state is State.FAIL


async def test_layout_gate_needs_the_migrated_columns() -> None:
    class Empty:
        async def execute(self, statement: Any) -> list[tuple[str, str]]:
            del statement
            return []

    result = await doctor.check_layout_schema_api(
        Context(Empty(), doctor.find_repository_root())  # type: ignore[arg-type]
    )
    assert result.state is State.FAIL and "database columns differ" in result.detail


def test_parity_report_fails_when_stale_and_warns_when_current(tmp_path: Path) -> None:
    report = tmp_path / "docs/generated/indicator-parity.md"
    report.parent.mkdir(parents=True)
    report.write_text("stale", encoding="utf-8")
    assert doctor.check_tradingview_report(Context(None, tmp_path)).state is State.FAIL
    current = doctor.check_tradingview_report(context())
    assert current.state is State.WARN and doctor.exit_code([current]) == 0


async def test_a_crashed_gate_becomes_a_named_failure() -> None:
    def crashes(ctx: Context) -> Check:
        del ctx
        raise RuntimeError("boom")

    result = await doctor._safe("fixture", crashes, context())  # noqa: SLF001
    assert result == Check("fixture", State.FAIL, "RuntimeError: boom")
    assert doctor.exit_code([result]) == 1


def test_root_cli_registers_indicators_doctor() -> None:
    args = cli.build_parser().parse_args(["indicators", "doctor", "--json"])
    assert args.command == "indicators"
    assert args.indicators_command == "doctor" and args.json is True
    assert callable(args.func)
