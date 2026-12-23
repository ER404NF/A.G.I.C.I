"""M7 drawings doctor: every report line can pass and can detect a broken contract."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from trading_platform import cli
from trading_platform.drawings import doctor
from trading_platform.drawings.doctor import Check, Context, State


class ColumnsSession:
    def __init__(self, columns: set[str]) -> None:
        self.columns = columns

    async def execute(self, statement: Any) -> list[tuple[str]]:
        del statement
        return [(column,) for column in self.columns]


def context(columns: set[str] | None = None) -> Context:
    root = doctor.find_repository_root()
    session = ColumnsSession(columns or doctor._DRAWING_COLUMNS)  # noqa: SLF001
    return Context(session, root)  # type: ignore[arg-type]


async def test_report_has_the_32_spec_lines_in_order_and_only_parity_warns() -> None:
    checks = await doctor.run_doctor(context())
    assert [check.name for check in checks] == [
        "drawing schema version",
        "geometry version",
        "DB migration",
        "drawing API",
        "IDOR authorization",
        "optimistic version conflicts",
        "coordinate adapter",
        "drawing state machine",
        "primitive renderer",
        "hit testing",
        "selection handles",
        "trend line",
        "ray",
        "horizontal/vertical lines",
        "rectangle",
        "arrow",
        "text",
        "range tools",
        "Fibonacci retracement",
        "Fibonacci extension",
        "magnet modes",
        "lock/hide",
        "timeframe visibility",
        "undo/redo",
        "z-order",
        "object tree",
        "cross-tab sync",
        "accessibility",
        "touch suite",
        "visual regression",
        "performance benchmark",
        "TradingView Fib parity report",
    ]
    by_state = {state: [check for check in checks if check.state is state] for state in State}
    assert len(by_state[State.PASS]) == 32
    assert by_state[State.WARN] == []
    assert by_state[State.FAIL] == []
    assert all(check.detail for check in checks)
    assert doctor.exit_code(checks) == 0


@pytest.mark.parametrize("name", doctor.SOURCE_FEATURES)
def test_every_source_gate_fails_when_its_artifacts_are_empty(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(doctor, "_read", lambda root, relative: "")
    result = doctor.check_source_feature(context(), name)
    assert result.state is State.FAIL
    assert "missing" in result.detail


def test_version_gates_detect_a_web_backend_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(doctor, "_web_version", lambda ctx, constant: 99)
    assert doctor.check_drawing_schema_version(context()).state is State.FAIL
    assert doctor.check_geometry_version(context()).state is State.FAIL


async def test_db_gate_reports_missing_columns() -> None:
    result = await doctor.check_db_migration(context({"drawing_id"}))
    assert result.state is State.FAIL
    assert "owner_user_id" in result.detail


def test_api_and_idor_gates_fail_when_routes_or_owner_filter_disappear(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(doctor, "_api_routes", lambda: {})
    assert doctor.check_drawing_api(context()).state is State.FAIL
    assert doctor.check_idor_authorization(context()).state is State.FAIL


def test_idor_gate_fails_when_repository_lookup_is_not_owner_scoped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(doctor, "_owned_source", lambda: "deleted_at only")
    result = doctor.check_idor_authorization(context())
    assert result.state is State.FAIL
    assert "owner_filter=False" in result.detail


def test_version_conflict_gate_fails_when_the_fixture_finds_a_problem(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(doctor, "_verify_version_contract", lambda: ["stale accepted"])
    result = doctor.check_optimistic_version_conflicts(context())
    assert result == Check("optimistic version conflicts", State.FAIL, "stale accepted")


def test_visual_gate_needs_all_eight_baselines(tmp_path: Path) -> None:
    spec = tmp_path / "apps/web/e2e/drawing-visual.spec.ts"
    spec.parent.mkdir(parents=True)
    spec.write_text("toHaveScreenshot deviceScaleFactor", encoding="utf-8")
    result = doctor.check_visual_regression(Context(None, tmp_path))
    assert result.state is State.FAIL and "found 0" in result.detail


def test_performance_gate_rejects_a_non_production_or_slow_artifact(tmp_path: Path) -> None:
    artifact = tmp_path / "docs/evidence/m07-drawing-benchmark.json"
    artifact.parent.mkdir(parents=True)
    artifact.write_text(json.dumps({"metadata": {"isProduction": False}}), encoding="utf-8")
    result = doctor.check_performance_benchmark(Context(None, tmp_path))
    assert result.state is State.FAIL
    assert "not from a production build" in result.detail and "pan fps" in result.detail


def test_parity_gate_claims_nothing_without_evidence_and_fails_a_mismatch(tmp_path: Path) -> None:
    ctx = Context(None, tmp_path)
    missing = doctor.check_tradingview_parity(ctx)
    assert missing.state is State.PASS and "no parity is claimed" in missing.detail
    assert doctor.exit_code([missing]) == 0

    report = tmp_path / "docs/evidence/m07-tradingview-fib-parity.json"
    report.parent.mkdir(parents=True)
    report.write_text(
        json.dumps(
            {"source_url": "https://example.test/reference", "vectors": [{"matches": False}]}
        ),
        encoding="utf-8",
    )
    mismatch = doctor.check_tradingview_parity(ctx)
    assert mismatch.state is State.FAIL and "indexes: [0]" in mismatch.detail


async def test_a_crashed_gate_becomes_a_named_failure() -> None:
    def crashes(ctx: Context) -> Check:
        del ctx
        raise RuntimeError("boom")

    result = await doctor._safe("fixture", crashes, context())  # noqa: SLF001
    assert result.state is State.FAIL
    assert result.name == "fixture" and "RuntimeError: boom" in result.detail
    assert doctor.exit_code([result]) == 1


def test_root_cli_registers_drawings_doctor() -> None:
    args = cli.build_parser().parse_args(["drawings", "doctor", "--json"])
    assert args.command == "drawings"
    assert args.drawings_command == "doctor" and args.json is True
    assert callable(args.func)
