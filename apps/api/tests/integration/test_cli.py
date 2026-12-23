"""M1.47/M1.48: the ``trading-platform`` CLI entrypoint.

``_check_database_reachable`` is tested against a fake engine/connection
(never a real socket) so the test suite stays fast and deterministic
regardless of this sandbox's own network behavior — which, while
manually verifying this module, turned out to *hang* rather than
instantly refuse a connection to a closed port, which is exactly the
kind of environment-specific behavior a unit test should not depend on.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest

import trading_platform.cli as cli
from trading_platform.core.config import Settings


class _FakeResult:
    """Mimics enough of SQLAlchemy's ``CursorResult``/``Result`` for
    ``.execute(...).first()`` call sites — ``row`` is either ``None``
    (no matching row) or a tuple-like value indexable at ``[0]``."""

    def __init__(self, row: object | None) -> None:
        self._row = row

    def first(self) -> object | None:
        return self._row


class _FakeConnection:
    def __init__(
        self,
        *,
        raise_on_connect: Exception | None = None,
        hang: bool = False,
        execute_result: _FakeResult | None = None,
    ) -> None:
        self._raise = raise_on_connect
        self._hang = hang
        self._execute_result = execute_result if execute_result is not None else _FakeResult(None)

    async def __aenter__(self) -> "_FakeConnection":
        if self._raise is not None:
            raise self._raise
        if self._hang:
            await asyncio.sleep(999)
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False

    async def execute(self, *args: object, **kwargs: object) -> _FakeResult:
        return self._execute_result


class _FakeEngine:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    def connect(self) -> _FakeConnection:
        return self._connection

    async def dispose(self) -> None:
        return None


def test_build_parser_registers_exactly_the_implemented_subcommands() -> None:
    parser = cli.build_parser()
    subactions = [
        action for action in parser._subparsers._group_actions if hasattr(action, "choices")
    ][0]
    assert set(subactions.choices) == {
        "config-check",
        "data-source-check",
        "db-check",
        "create-owner",
        "export-openapi",
        "api",
        "worker",
        "doctor",
        "instrument-master",  # M3.18
        "market-data",  # M4.65
        "reference-data",  # M4.30, M4.31, M4.122
        "fundamentals",  # M8.11, M8.77, M8.95
        "news",  # M9.42
        "assistant",  # M10.129
        "drawings",  # M7.134
        "indicators",  # M6 doctor
    }


def test_worker_is_registered() -> None:
    args = cli.build_parser().parse_args(["worker"])
    assert args.func is cli._cmd_worker


def test_worker_command_runs_the_worker_until_stopped_and_disposes_the_engine(
    monkeypatch, settings_factory
) -> None:
    """M1.15.5: settings -> engine -> Worker(...).run(stop); the engine is
    always disposed and signal handlers are installed (the real signal
    module is patched so this test never touches process signals)."""

    import signal

    from trading_platform.jobs import worker as worker_module

    settings = settings_factory(worker_poll_interval_seconds=0.25, job_lease_seconds=9)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    calls: dict[str, Any] = {"signals": []}

    class _Engine:
        disposed = False

        async def dispose(self) -> None:
            _Engine.disposed = True

    class _FakeWorker:
        def __init__(self, **kwargs: Any) -> None:
            calls["config"] = kwargs["config"]

        async def run(self, stop: Any) -> None:
            calls["stop_is_event"] = hasattr(stop, "set")

    monkeypatch.setattr("trading_platform.db.engine.create_database_engine", lambda s: _Engine())
    monkeypatch.setattr(worker_module, "Worker", _FakeWorker)
    monkeypatch.setattr(signal, "signal", lambda signum, handler: calls["signals"].append(signum))

    assert cli._cmd_worker(cli.build_parser().parse_args(["worker"])) == 0

    config = calls["config"]
    assert config.poll_interval_seconds == 0.25
    assert config.lease_seconds == 9
    assert calls["stop_is_event"] is True
    assert signal.SIGINT in calls["signals"]
    assert _Engine.disposed


def test_create_owner_requires_email() -> None:
    parser = cli.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["create-owner"])


def test_api_command_avoids_uvicorns_hardcoded_proactor_loop_on_windows(monkeypatch) -> None:
    """Regression test: uvicorn's own 'auto'/'asyncio' loop factories
    hardcode ProactorEventLoop on win32 regardless of the event-loop
    policy `main()` sets — verified directly by reading uvicorn's
    source and by running a real server. `loop='none'` is the setting
    that actually respects the policy instead."""

    captured: dict[str, object] = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: captured.update(kwargs))

    cli._cmd_api(argparse.Namespace(host="127.0.0.1", port=8000, reload=False))

    if sys.platform == "win32":
        assert captured["loop"] == "none"
    else:
        assert captured["loop"] == "auto"


def test_api_command_runs_a_single_worker_process(monkeypatch) -> None:
    """M1.39: exactly one API worker process in local development —
    rate limiting/session state/job queue aren't yet safe to run
    multi-process. Guards against a future edit casually adding
    `workers=` to `_cmd_api` without re-checking that prerequisite
    list."""

    captured: dict[str, object] = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: captured.update(kwargs))

    cli._cmd_api(argparse.Namespace(host="127.0.0.1", port=8000, reload=False))

    assert captured.get("workers") in (None, 1)


def test_api_subcommand_exposes_no_workers_flag() -> None:
    """M1.39: no `--workers` flag should exist until the pre-scaling
    checklist (shared rate limits, WebSocket registry, DB-backed
    session state, separate job-queue process) can be answered."""

    parser = cli.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["api", "--workers", "4"])


def test_config_check_passes_with_valid_settings(settings_factory, monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: settings_factory(app_env="test"))
    exit_code = cli.main(["config-check"])
    assert exit_code == 0
    assert "PASS" in capsys.readouterr().out


def test_config_check_fails_when_settings_invalid(monkeypatch, capsys) -> None:
    def _raise() -> Settings:
        raise ValueError("boom")

    monkeypatch.setattr(cli, "get_settings", _raise)
    exit_code = cli.main(["config-check"])
    assert exit_code == 1
    assert "FAIL" in capsys.readouterr().out


def test_data_source_check_passes_against_the_real_registry(
    settings_factory, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: settings_factory(app_env="test"))
    exit_code = cli.main(["data-source-check"])
    assert exit_code == 0
    output = capsys.readouterr().out
    assert "PASS" in output
    assert "definitions" in output


def test_data_source_check_fails_when_the_registry_is_broken(
    settings_factory, tmp_path: Path, monkeypatch, capsys
) -> None:
    broken = tmp_path / "broken.yaml"
    broken.write_text("not: [valid, yaml", encoding="utf-8")
    monkeypatch.setattr(
        cli, "get_settings", lambda: settings_factory(app_env="test", data_source_config=broken)
    )
    exit_code = cli.main(["data-source-check"])
    assert exit_code == 1
    assert "FAIL" in capsys.readouterr().out


def test_export_openapi_writes_a_valid_schema_file(
    settings_factory, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: settings_factory(app_env="test"))
    output_path = tmp_path / "openapi.json"
    exit_code = cli.main(["export-openapi", str(output_path)])
    assert exit_code == 0
    schema = json.loads(output_path.read_text(encoding="utf-8"))
    assert schema["info"]["version"] == "0.1.0"
    assert "/health/live" in schema["paths"]


def test_export_openapi_writes_lf_line_endings_on_every_platform(
    settings_factory, tmp_path: Path, monkeypatch
) -> None:
    """Text mode on Windows would write CRLF, and ``check-api-contract-drift.mjs`` compares bytes:
    the committed (LF, see .gitattributes) contract would always look stale on a fresh Windows
    checkout."""

    monkeypatch.setattr(cli, "get_settings", lambda: settings_factory(app_env="test"))
    output_path = tmp_path / "openapi.json"
    assert cli.main(["export-openapi", str(output_path)]) == 0
    data = output_path.read_bytes()
    assert b"\r" not in data
    assert data.startswith(b"{\n")


def test_export_openapi_is_deterministic_across_separate_app_instances(
    settings_factory, tmp_path: Path, monkeypatch
) -> None:
    """M1.53's DoD gate requires "OpenAPI exports deterministically."
    FastAPI caches `app.openapi()` per instance, so calling it twice on
    the *same* app would trivially match — this instead builds two
    fully independent `create_app()` instances (the same thing 2
    separate `export-openapi` CLI invocations, or the drift check's
    own regenerate-and-diff, actually do) and asserts byte-identical
    output. If this weren't true, `check-api-contract-drift.mjs`'s own
    diff-based drift detection would be unreliable."""

    monkeypatch.setattr(cli, "get_settings", lambda: settings_factory(app_env="test"))

    first_path = tmp_path / "first.json"
    second_path = tmp_path / "second.json"
    assert cli.main(["export-openapi", str(first_path)]) == 0
    assert cli.main(["export-openapi", str(second_path)]) == 0

    assert first_path.read_text(encoding="utf-8") == second_path.read_text(encoding="utf-8")


async def test_check_database_reachable_reports_success_for_a_real_connection(
    settings_factory, monkeypatch
) -> None:
    monkeypatch.setattr(
        "trading_platform.db.engine.create_database_engine",
        lambda settings: _FakeEngine(_FakeConnection()),
    )
    ok, detail = await cli._check_database_reachable(settings_factory(app_env="test"))
    assert ok is True
    assert detail == "reachable"


async def test_check_database_reachable_reports_the_real_connection_error(
    settings_factory, monkeypatch
) -> None:
    monkeypatch.setattr(
        "trading_platform.db.engine.create_database_engine",
        lambda settings: _FakeEngine(
            _FakeConnection(raise_on_connect=OSError("connection refused"))
        ),
    )
    ok, detail = await cli._check_database_reachable(settings_factory(app_env="test"))
    assert ok is False
    assert "connection refused" in detail


async def test_check_database_reachable_times_out_instead_of_hanging_forever(
    settings_factory, monkeypatch
) -> None:
    monkeypatch.setattr(cli, "_DB_CHECK_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(
        "trading_platform.db.engine.create_database_engine",
        lambda settings: _FakeEngine(_FakeConnection(hang=True)),
    )
    ok, detail = await cli._check_database_reachable(settings_factory(app_env="test"))
    assert ok is False
    assert "timed out" in detail


def test_db_check_command_surfaces_the_reachability_result(
    settings_factory, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: settings_factory(app_env="test"))

    async def _fake_check(settings: Settings) -> tuple[bool, str]:
        return False, "connection refused"

    monkeypatch.setattr(cli, "_check_database_reachable", _fake_check)
    exit_code = cli.main(["db-check"])
    assert exit_code == 1
    assert "FAIL" in capsys.readouterr().out


def test_doctor_reports_fail_overall_without_a_database(
    settings_factory, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: settings_factory(app_env="test"))

    async def _fake_check(settings: Settings) -> tuple[bool, str]:
        return False, "connection refused"

    monkeypatch.setattr(cli, "_check_database_reachable", _fake_check)
    exit_code = cli.main(["doctor"])
    output = capsys.readouterr().out
    assert exit_code == 1
    assert "Trading Platform Doctor" in output
    assert "Overall:" in output
    assert "FAIL" in output
    # Never a raw provider credential value, even if one happened to be set.
    assert "names only, never values" in output


def test_doctor_reports_pass_overall_when_database_is_reachable(
    settings_factory, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: settings_factory(app_env="test"))

    async def _fake_db_check(settings: Settings) -> tuple[bool, str]:
        return True, "reachable"

    async def _fake_head_check(settings: Settings) -> tuple[bool, str]:
        return True, ""

    async def _fake_owner_check(settings: Settings) -> tuple[bool, str]:
        return True, "configured"

    monkeypatch.setattr(cli, "_check_database_reachable", _fake_db_check)
    monkeypatch.setattr(cli, "_check_migration_head", _fake_head_check)
    monkeypatch.setattr(cli, "_check_owner_account", _fake_owner_check)

    async def _fake_m3_checks(settings: Settings) -> list[tuple[str, bool | None, str]]:
        return [("pg_trgm", True, "installed"), ("Search projection", None, "no instruments yet")]

    monkeypatch.setattr(cli, "_m3_doctor_checks", _fake_m3_checks)
    exit_code = cli.main(["doctor"])
    output = capsys.readouterr().out
    assert exit_code == 0
    assert output.count("FAIL") == 0
    assert "Migration head:" in output
    assert "Owner account:" in output
    assert "pg_trgm:" in output and "Search projection:" in output  # M3.26 lines are shown


def test_doctor_reports_a_failing_m3_check_instead_of_hiding_it(
    settings_factory, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: settings_factory(app_env="test"))

    async def _ok(settings: Settings) -> tuple[bool, str]:
        return True, ""

    async def _broken(settings: Settings) -> list[tuple[str, bool | None, str]]:
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "_check_database_reachable", _ok)
    monkeypatch.setattr(cli, "_check_migration_head", _ok)
    monkeypatch.setattr(cli, "_check_owner_account", _ok)
    monkeypatch.setattr(cli, "_m3_doctor_checks", _broken)
    assert cli.main(["doctor"]) == 1
    output = capsys.readouterr().out
    assert "Instrument master:" in output and "FAIL" in output


def test_doctor_fails_immediately_when_settings_are_invalid(monkeypatch, capsys) -> None:
    def _raise() -> Settings:
        raise ValueError("boom")

    monkeypatch.setattr(cli, "get_settings", _raise)
    exit_code = cli.main(["doctor"])
    output = capsys.readouterr().out
    assert exit_code == 1
    assert "Trading Platform Doctor" in output
    assert "Environment:" in output
    assert "FAIL" in output
    assert "Overall:" in output


def test_doctor_reports_a_broken_m0_registry(
    settings_factory, tmp_path: Path, monkeypatch, capsys
) -> None:
    broken = tmp_path / "broken.yaml"
    broken.write_text("not: [valid, yaml", encoding="utf-8")
    monkeypatch.setattr(
        cli, "get_settings", lambda: settings_factory(app_env="test", data_source_config=broken)
    )

    async def _fake_db_check(settings: Settings) -> tuple[bool, str]:
        return True, "reachable"

    async def _fake_head_check(settings: Settings) -> tuple[bool, str]:
        return True, ""

    async def _fake_owner_check(settings: Settings) -> tuple[bool, str]:
        return True, "configured"

    monkeypatch.setattr(cli, "_check_database_reachable", _fake_db_check)
    monkeypatch.setattr(cli, "_check_migration_head", _fake_head_check)
    monkeypatch.setattr(cli, "_check_owner_account", _fake_owner_check)
    exit_code = cli.main(["doctor"])
    output = capsys.readouterr().out
    assert exit_code == 1
    assert "M0 registry:" in output
    assert "FAIL" in output


async def test_check_migration_head_passes_when_db_matches_script_head(
    settings_factory, monkeypatch
) -> None:
    class _Script:
        def __init__(self, path: str) -> None:
            pass

        def get_current_head(self) -> str:
            return "abc123"

    monkeypatch.setattr("alembic.script.ScriptDirectory", _Script)
    monkeypatch.setattr(
        "trading_platform.db.engine.create_database_engine",
        lambda settings: _FakeEngine(_FakeConnection(execute_result=_FakeResult(("abc123",)))),
    )
    ok, detail = await cli._check_migration_head(settings_factory(app_env="test"))
    assert ok is True
    assert detail == ""


async def test_check_migration_head_fails_on_version_mismatch(
    settings_factory, monkeypatch
) -> None:
    class _Script:
        def __init__(self, path: str) -> None:
            pass

        def get_current_head(self) -> str:
            return "new456"

    monkeypatch.setattr("alembic.script.ScriptDirectory", _Script)
    monkeypatch.setattr(
        "trading_platform.db.engine.create_database_engine",
        lambda settings: _FakeEngine(_FakeConnection(execute_result=_FakeResult(("old123",)))),
    )
    ok, detail = await cli._check_migration_head(settings_factory(app_env="test"))
    assert ok is False
    assert "old123" in detail
    assert "new456" in detail


async def test_check_migration_head_fails_when_no_migrations_applied(
    settings_factory, monkeypatch
) -> None:
    class _Script:
        def __init__(self, path: str) -> None:
            pass

        def get_current_head(self) -> str:
            return "abc123"

    monkeypatch.setattr("alembic.script.ScriptDirectory", _Script)
    monkeypatch.setattr(
        "trading_platform.db.engine.create_database_engine",
        lambda settings: _FakeEngine(_FakeConnection(execute_result=_FakeResult(None))),
    )
    ok, detail = await cli._check_migration_head(settings_factory(app_env="test"))
    assert ok is False
    assert "no migrations applied" in detail


async def test_check_owner_account_reports_configured_and_missing(
    settings_factory, monkeypatch
) -> None:
    monkeypatch.setattr(
        "trading_platform.db.engine.create_database_engine",
        lambda settings: _FakeEngine(_FakeConnection(execute_result=_FakeResult(("id",)))),
    )
    ok, detail = await cli._check_owner_account(settings_factory(app_env="test"))
    assert (ok, detail) == (True, "configured")

    monkeypatch.setattr(
        "trading_platform.db.engine.create_database_engine",
        lambda settings: _FakeEngine(_FakeConnection(execute_result=_FakeResult(None))),
    )
    ok, detail = await cli._check_owner_account(settings_factory(app_env="test"))
    assert ok is False
    assert "create-owner" in detail


class _FakeSession:
    def __init__(self, *, existing_owner: bool = False, duplicate_email: bool = False) -> None:
        self._existing_owner = existing_owner
        self._duplicate_email = duplicate_email
        self.added: list[object] = []
        self.committed = False
        self.rolled_back = False

    async def __aenter__(self) -> "_FakeSession":
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False

    async def execute(self, *args: object, **kwargs: object) -> _FakeResult:
        return _FakeResult(("existing",) if self._existing_owner else None)

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        if self._duplicate_email:
            from sqlalchemy.exc import IntegrityError

            raise IntegrityError("INSERT", {}, Exception("duplicate key"))

    async def rollback(self) -> None:
        self.rolled_back = True

    async def commit(self) -> None:
        self.committed = True


def _frozen_clock():
    from datetime import UTC, datetime

    from trading_platform.core.clock import FrozenClock

    return FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))


async def test_create_owner_persists_user_and_audit_event_without_password() -> None:
    session = _FakeSession()
    ok, detail = await cli._create_owner(
        lambda: session,
        email="o@example.com",
        password="correct horse",
        recover=False,
        clock=_frozen_clock(),
    )
    assert ok is True
    assert session.committed is True
    user, audit = session.added
    assert user.is_owner is True
    assert user.password_hash != "correct horse"
    assert audit.category == "owner" and audit.operation == "created"
    assert "correct horse" not in str(audit.metadata_)
    assert user.password_hash not in str(audit.metadata_)


async def test_create_owner_refuses_a_second_owner_unless_recover() -> None:
    session = _FakeSession(existing_owner=True)
    ok, detail = await cli._create_owner(
        lambda: session,
        email="o@example.com",
        password="pw123456",
        recover=False,
        clock=_frozen_clock(),
    )
    assert ok is False and "already exists" in detail
    assert session.added == [] and session.committed is False

    session = _FakeSession(existing_owner=True)
    ok, _ = await cli._create_owner(
        lambda: session,
        email="o@example.com",
        password="pw123456",
        recover=True,
        clock=_frozen_clock(),
    )
    assert ok is True and session.committed is True


async def test_create_owner_reports_duplicate_email() -> None:
    session = _FakeSession(duplicate_email=True)
    ok, detail = await cli._create_owner(
        lambda: session,
        email="o@example.com",
        password="pw123456",
        recover=False,
        clock=_frozen_clock(),
    )
    assert ok is False and "already exists" in detail
    assert session.rolled_back is True and session.committed is False


def test_create_owner_command_rejects_short_and_mismatched_passwords(
    settings_factory, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: settings_factory(app_env="test"))

    async def _boom(*args: object, **kwargs: object) -> tuple[bool, str]:
        raise AssertionError("must not touch the database")

    monkeypatch.setattr(cli, "_create_owner", _boom)

    monkeypatch.setattr("getpass.getpass", lambda prompt="": "short")
    assert cli.main(["create-owner", "--email", "a@b.co"]) == 1
    assert "at least" in capsys.readouterr().out

    answers = iter(["longenough1", "different1"])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(answers))
    assert cli.main(["create-owner", "--email", "a@b.co"]) == 1
    assert "do not match" in capsys.readouterr().out


class _RecoverySession(_FakeSession):
    """A duplicate-email flush, then a lookup that returns the existing user."""

    def __init__(self, existing_user: object | None) -> None:
        super().__init__(duplicate_email=True)
        self._existing_user = existing_user
        self.statements: list[object] = []

    async def execute(self, statement: object, *args: object, **kwargs: object) -> Any:
        self.statements.append(statement)
        existing = self._existing_user

        class _Result:
            def first(self) -> None:  # the "does an owner already exist?" probe
                return None

            def scalar_one_or_none(self) -> object | None:
                return existing

        return _Result()


async def test_recover_resets_an_existing_accounts_password_and_revokes_its_sessions() -> None:
    from datetime import UTC, datetime

    from trading_platform.core.security import hash_password, verify_password
    from trading_platform.db.models import User

    user = User(
        id=__import__("uuid").uuid4(),
        email="o@example.com",
        password_hash=hash_password("old-password"),
        is_active=False,
        is_owner=False,
        updated_at=datetime(2020, 1, 1, tzinfo=UTC),
    )
    session = _RecoverySession(user)

    ok, detail = await cli._create_owner(
        lambda: session,
        email="o@example.com",
        password="brand-new-password",
        recover=True,
        clock=_frozen_clock(),
    )

    assert ok is True and "recovered" in detail and "revoked" in detail
    assert verify_password(user.password_hash, "brand-new-password")
    assert not verify_password(user.password_hash, "old-password")
    assert user.is_owner is True and user.is_active is True
    assert session.rolled_back is True and session.committed is True
    assert "UPDATE auth_sessions" in str(session.statements[-1])
    audit = [obj for obj in session.added if getattr(obj, "category", None) == "owner"][-1]
    assert audit.operation == "recovered"
    assert audit.metadata_ == {"email": "o@example.com"}
    assert "brand-new-password" not in str(audit.metadata_)


async def test_recover_reports_a_vanished_user_instead_of_crashing() -> None:
    session = _RecoverySession(None)
    ok, detail = await cli._create_owner(
        lambda: session,
        email="o@example.com",
        password="pw123456",
        recover=True,
        clock=_frozen_clock(),
    )
    assert ok is False and "already exists" in detail
    assert session.committed is False
