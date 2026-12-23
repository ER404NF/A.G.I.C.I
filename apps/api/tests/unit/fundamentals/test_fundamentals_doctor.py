"""M8.111: every capability line exists, none fails, and a broken capability would."""

from __future__ import annotations

from pathlib import Path

import pytest

from trading_platform.fundamentals import doctor


def test_the_doctor_reports_every_capability_and_none_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(doctor, "sec_user_agent", lambda: None)
    checks = doctor.run_doctor()
    assert len(checks) == 34 and len({c.name for c in checks}) == 34
    assert [c for c in checks if c.state is doctor.State.FAIL] == []
    assert [c.name for c in checks if c.state is doctor.State.WARN] == [
        "SEC declared User-Agent",
        "KAP financial report ingestion",
        "KAP consolidation/currency/period semantics",
        "KAP public source contract review",
    ]
    assert doctor.exit_code(checks) == 0


def test_missing_tests_or_a_broken_parser_fail_the_doctor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def broken(*_: object, **__: object) -> None:
        raise ValueError("parser broke")

    monkeypatch.setattr(doctor, "parse_companyfacts", broken)
    failed = {c.name for c in doctor.run_doctor(tmp_path) if c.state is doctor.State.FAIL}
    assert {"SEC companyfacts ingestion", "Decimal fact storage", "fundamentals API"} <= failed
    assert doctor.exit_code(doctor.run_doctor(tmp_path)) == 1
