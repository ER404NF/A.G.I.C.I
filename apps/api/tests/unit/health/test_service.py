"""M1.21: liveness/readiness checks.

Deliberately does not mock a database — M1.7 (Database foundation)
doesn't exist yet in this codebase, so readiness against the real,
un-provisioned repo (no database/migration check injected) must
honestly report not-ready, not a fabricated "ok".
"""

from pathlib import Path

from trading_platform.health.service import (
    CheckResult,
    CheckStatus,
    check_liveness,
    check_readiness,
)


async def _ok_check() -> CheckResult:
    return CheckResult(status=CheckStatus.OK)


async def _failing_check() -> CheckResult:
    return CheckResult(status=CheckStatus.ERROR, detail="dependency unreachable")


def test_liveness_is_always_ok() -> None:
    assert check_liveness().status == CheckStatus.OK


async def test_readiness_is_honestly_not_ready_without_db_or_migration_checks(
    settings_factory,
) -> None:
    result = await check_readiness(settings_factory())
    assert result.checks["database"] == CheckStatus.NOT_CONFIGURED
    assert result.checks["migrations"] == CheckStatus.NOT_CONFIGURED
    assert result.status == CheckStatus.ERROR
    assert result.is_ready is False


async def test_readiness_checks_dict_has_exactly_the_spec_keys(settings_factory) -> None:
    result = await check_readiness(settings_factory())
    assert set(result.checks) == {"database", "migrations", "data_source_registry", "data_root"}


async def test_readiness_against_the_real_data_sources_registry_is_ok(settings_factory) -> None:
    result = await check_readiness(settings_factory())
    assert result.checks["data_source_registry"] == CheckStatus.OK


async def test_readiness_detects_a_broken_data_source_registry(
    settings_factory, tmp_path: Path
) -> None:
    broken = tmp_path / "broken.yaml"
    broken.write_text("not: [valid, yaml", encoding="utf-8")
    settings = settings_factory(data_source_config=broken)
    result = await check_readiness(settings)
    assert result.checks["data_source_registry"] == CheckStatus.ERROR
    assert result.status == CheckStatus.ERROR


async def test_readiness_data_root_ok_for_a_real_writable_directory(
    settings_factory, tmp_path: Path
) -> None:
    result = await check_readiness(settings_factory())
    assert result.checks["data_root"] == CheckStatus.OK
    # The writability probe must not leave anything behind.
    assert list(tmp_path.iterdir()) == [tmp_path / "postgres_password"]


async def test_readiness_data_root_error_if_directory_removed_after_startup(
    settings_factory, tmp_path: Path
) -> None:
    data_root = tmp_path / "data"
    data_root.mkdir()
    settings = settings_factory(data_root=data_root)
    data_root.rmdir()  # simulate removal after Settings already validated it existed
    result = await check_readiness(settings)
    assert result.checks["data_root"] == CheckStatus.ERROR


async def test_readiness_becomes_ok_when_database_and_migrations_are_injected_and_pass(
    settings_factory,
) -> None:
    result = await check_readiness(
        settings_factory(),
        database_check=_ok_check,
        migration_check=_ok_check,
    )
    assert result.status == CheckStatus.OK
    assert result.is_ready is True


async def test_readiness_reflects_a_failing_injected_database_check(settings_factory) -> None:
    result = await check_readiness(
        settings_factory(),
        database_check=_failing_check,
        migration_check=_ok_check,
    )
    assert result.checks["database"] == CheckStatus.ERROR
    assert result.status == CheckStatus.ERROR


async def test_readiness_data_root_error_if_not_writable(settings_factory, monkeypatch) -> None:
    """A data root that exists but isn't writable (e.g. permissions) —
    distinct from `test_readiness_data_root_error_if_directory_removed_
    after_startup`, which covers 'exists' failing, not 'exists but
    write fails'."""

    settings = settings_factory()  # secret file must be written before the patch below

    def _raise(self: Path, *args: object, **kwargs: object) -> None:
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "write_text", _raise)

    result = await check_readiness(settings)
    assert result.checks["data_root"] == CheckStatus.ERROR
