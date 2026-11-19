"""M1.6.1/M1.6.2: the Settings boundary and its fail-fast rules.

Deliberately does not mock the repo root or the real ``.env.example``.
``test_default_construction_fails_fast_without_a_real_secret`` passes
``_env_file=None`` so it exercises the code-level default
(``secrets/postgres_password``, never populated with real content — a
real local Postgres setup uses ``secrets/postgres_password.local`` via a
gitignored ``.env`` override instead, precisely so this default stays
empty) directly against the real repo tree, no mocking needed.
``test_get_settings_is_cached_and_bypassable`` exercises the *full*
resolution chain including ``.env``, so it monkeypatches
``POSTGRES_PASSWORD_FILE`` to a guaranteed-nonexistent path rather than
assuming this checkout has no local secrets configured — a developer
who has set up real local Postgres per the runbook otherwise makes that
test's outcome depend on machine state instead of the code under test.
"""

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from trading_platform.core.config import Settings, get_settings

REPO_ROOT = Path(__file__).resolve().parents[5]


def _secret_file(tmp_path: Path, name: str, content: str) -> Path:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


def _valid_kwargs(tmp_path: Path) -> dict:
    return {
        "postgres_password_file": _secret_file(tmp_path, "postgres_password", "hunter2"),
        "data_root": REPO_ROOT / "data",
        "data_source_config": REPO_ROOT / "config" / "data_sources.yaml",
    }


def _assert_env_file_matches_settings_field_names(env_file: Path) -> None:
    env_text = env_file.read_text(encoding="utf-8")
    keys = {
        line.split("=", 1)[0]
        for line in env_text.splitlines()
        if line and not line.startswith("#") and "=" in line
    }
    settings_env_names = {name.upper() for name in Settings.model_fields}
    # Provider (M0.5) credential keys are intentionally not modeled on
    # Settings yet (see core/config.py's module docstring) — exclude them.
    app_keys = {
        k
        for k in keys
        if not k.endswith(
            ("_API_KEY", "_API_KEY_ID", "_API_SECRET_KEY", "_KEY", "_REGISTRATION_KEY")
        )
    }
    app_keys -= {
        "SEC_USER_AGENT_APP_NAME",
        "SEC_USER_AGENT_CONTACT_EMAIL",
        # MKK's HTTP Basic pair: the user half of a provider credential (the key half ends _API_KEY)
        "MKK_API_USER",
    }
    missing = app_keys - settings_env_names
    assert not missing, f"{env_file.relative_to(REPO_ROOT)} keys with no Settings field: {missing}"


def test_env_example_matches_settings_field_names() -> None:
    _assert_env_file_matches_settings_field_names(REPO_ROOT / ".env.example")


@pytest.mark.parametrize(
    "filename",
    ["development.example.env", "test.example.env", "production.example.env"],
)
def test_environment_overlay_matches_settings_field_names(filename: str) -> None:
    """M1.3 reserves ``config/environments/*.example.env`` alongside the
    root ``.env.example`` — each must reference real Settings fields
    too, not just the root file."""
    _assert_env_file_matches_settings_field_names(REPO_ROOT / "config" / "environments" / filename)


def test_relative_paths_start_at_the_repository_root_not_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`.env.example` writes `./data`, `./config/data_sources.yaml` and `./secrets/...`. Run from
    another directory (the bootstrap script runs `alembic` with `--directory apps/api`) they used to
    resolve against that directory, and a clean checkout failed with
    "DATA_SOURCE_CONFIG does not exist"."""

    import trading_platform.core.config as config_module

    root = tmp_path / "repo"
    (root / "data").mkdir(parents=True)
    (root / "config").mkdir()
    (root / "config" / "data_sources.yaml").write_text("sources: []", encoding="utf-8")
    (root / "secrets").mkdir()
    (root / "secrets" / "postgres_password").write_text("hunter2", encoding="utf-8")
    (root / "secrets" / "session_pepper").write_text("p" * 40, encoding="utf-8")
    elsewhere = tmp_path / "apps" / "api"
    elsewhere.mkdir(parents=True)
    monkeypatch.setattr(config_module, "_REPO_ROOT", root)
    monkeypatch.chdir(elsewhere)

    settings = Settings(
        _env_file=None,
        postgres_password_file=Path("./secrets/postgres_password"),
        session_pepper_file=Path("./secrets/session_pepper"),
        data_root=Path("./data"),
        data_source_config=Path("./config/data_sources.yaml"),
    )

    assert settings.postgres_password_file == root / "secrets" / "postgres_password"
    assert settings.session_pepper_file == root / "secrets" / "session_pepper"
    assert settings.data.root == root / "data"
    assert settings.data.source_config == root / "config" / "data_sources.yaml"
    assert settings.database.password == "hunter2"
    assert settings.session.pepper == "p" * 40


def test_an_absolute_path_is_left_exactly_as_given(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, **_valid_kwargs(tmp_path))
    assert settings.postgres_password_file == tmp_path / "postgres_password"
    assert settings.data.root == REPO_ROOT / "data"


def test_default_construction_fails_fast_without_a_real_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # CI (and a developer's shell) may point POSTGRES_PASSWORD_FILE at a real secret; this test
    # is about the code-level default, so the process environment must not leak into it.
    monkeypatch.delenv("POSTGRES_PASSWORD_FILE", raising=False)
    with pytest.raises(ValidationError, match="POSTGRES_PASSWORD_FILE"):
        Settings(_env_file=None)


def test_valid_settings_build_nested_groups(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, **_valid_kwargs(tmp_path))
    assert settings.database.password == "hunter2"
    assert settings.database.dsn.startswith("postgresql+psycopg://")
    assert settings.session.cookie_name == "__Host-trading_session"
    assert settings.session.pepper is None
    assert settings.data.root.is_dir()
    assert settings.observability.otel_enabled is False


def test_empty_password_file_fails_fast(tmp_path: Path) -> None:
    kwargs = _valid_kwargs(tmp_path)
    kwargs["postgres_password_file"] = _secret_file(tmp_path, "postgres_password", "   ")
    with pytest.raises(ValidationError, match="POSTGRES_PASSWORD_FILE is empty"):
        Settings(_env_file=None, **kwargs)


def test_missing_password_file_fails_fast(tmp_path: Path) -> None:
    kwargs = _valid_kwargs(tmp_path)
    kwargs["postgres_password_file"] = tmp_path / "does-not-exist"
    with pytest.raises(ValidationError, match="does not exist"):
        Settings(_env_file=None, **kwargs)


@pytest.mark.parametrize("ttl_field", ["session_idle_ttl_seconds", "session_absolute_ttl_seconds"])
def test_non_positive_session_ttl_fails_fast(tmp_path: Path, ttl_field: str) -> None:
    kwargs = _valid_kwargs(tmp_path)
    kwargs[ttl_field] = 0
    with pytest.raises(ValidationError, match="positive"):
        Settings(_env_file=None, **kwargs)


@pytest.mark.parametrize("origin", ["not-a-url", "ftp://example.com", ""])
def test_invalid_frontend_origin_fails_fast(tmp_path: Path, origin: str) -> None:
    kwargs = _valid_kwargs(tmp_path)
    kwargs["app_frontend_origin"] = origin
    with pytest.raises(ValidationError, match="APP_FRONTEND_ORIGIN"):
        Settings(_env_file=None, **kwargs)


def test_production_with_debug_fails_fast(tmp_path: Path) -> None:
    kwargs = _valid_kwargs(tmp_path)
    kwargs["app_env"] = "production"
    kwargs["app_debug"] = True
    with pytest.raises(ValidationError, match="APP_DEBUG"):
        Settings(_env_file=None, **kwargs)


def test_production_without_secure_cookies_fails_fast(tmp_path: Path) -> None:
    kwargs = _valid_kwargs(tmp_path)
    kwargs["app_env"] = "production"
    kwargs["session_cookie_secure"] = False
    with pytest.raises(ValidationError, match="SESSION_COOKIE_SECURE"):
        Settings(_env_file=None, **kwargs)


def test_production_is_otherwise_allowed(tmp_path: Path) -> None:
    kwargs = _valid_kwargs(tmp_path)
    kwargs["app_env"] = "production"
    settings = Settings(_env_file=None, **kwargs)
    assert settings.app_env == "production"


def test_host_prefixed_cookie_name_requires_secure_even_outside_production(
    tmp_path: Path,
) -> None:
    """M1.8.5: a '__Host-' cookie name is meaningless without Secure —
    browsers reject it outright. Must fail fast even in development,
    not only under the separate production-specific rule (which never
    fires here since app_env stays 'development')."""

    kwargs = _valid_kwargs(tmp_path)
    kwargs["app_env"] = "development"
    kwargs["session_cookie_secure"] = False
    with pytest.raises(ValidationError, match="__Host-"):
        Settings(_env_file=None, **kwargs)


def test_insecure_cookie_is_allowed_with_a_non_host_prefixed_dev_cookie_name(
    tmp_path: Path,
) -> None:
    """The spec's own documented workaround: a distinct dev cookie name
    (e.g. 'trading_session_dev') is exactly how insecure local
    development is meant to opt out of the '__Host-' prefix rule."""

    kwargs = _valid_kwargs(tmp_path)
    kwargs["app_env"] = "development"
    kwargs["session_cookie_secure"] = False
    kwargs["session_cookie_name"] = "trading_session_dev"
    settings = Settings(_env_file=None, **kwargs)
    assert settings.session.cookie_name == "trading_session_dev"
    assert settings.session.cookie_secure is False


def test_malformed_env_var_fails_fast_and_identifies_the_field_without_leaking_secrets(
    tmp_path: Path,
) -> None:
    """M1.52's failure-mode table: 'malformed env var -> Pydantic
    validation -> fail startup, identify field but not secret.' The
    real secret content ('hunter2', from `_valid_kwargs`) must never
    appear in the validation error, even though the error does name
    the offending field."""

    kwargs = _valid_kwargs(tmp_path)
    kwargs["postgres_port"] = "not-a-port-number"
    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None, **kwargs)

    message = str(exc_info.value)
    assert "postgres_port" in message.lower()
    assert "hunter2" not in message


@pytest.mark.parametrize("valid_env", ["test", "development", "production"])
def test_app_env_accepts_exactly_the_three_m1_38_required_environments(
    tmp_path: Path, valid_env: str
) -> None:
    kwargs = _valid_kwargs(tmp_path)
    kwargs["app_env"] = valid_env
    settings = Settings(_env_file=None, **kwargs)
    assert settings.app_env == valid_env


@pytest.mark.parametrize("invalid_env", ["staging", "prod", "Production", "local", ""])
def test_app_env_rejects_staging_and_any_other_unrecognized_value(
    tmp_path: Path, invalid_env: str
) -> None:
    """M1.38: only test/development/production are defined for M1 —
    'staging may be added once there is an actual remote environment,'
    which does not exist yet."""

    kwargs = _valid_kwargs(tmp_path)
    kwargs["app_env"] = invalid_env
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **kwargs)


def test_nonexistent_provider_registry_path_fails_fast(tmp_path: Path) -> None:
    kwargs = _valid_kwargs(tmp_path)
    kwargs["data_source_config"] = tmp_path / "does-not-exist.yaml"
    with pytest.raises(ValidationError, match="DATA_SOURCE_CONFIG"):
        Settings(_env_file=None, **kwargs)


def test_data_root_must_be_a_directory(tmp_path: Path) -> None:
    kwargs = _valid_kwargs(tmp_path)
    not_a_dir = tmp_path / "file.txt"
    not_a_dir.write_text("x", encoding="utf-8")
    kwargs["data_root"] = not_a_dir
    with pytest.raises(ValidationError, match="DATA_ROOT"):
        Settings(_env_file=None, **kwargs)


def test_session_pepper_is_optional(tmp_path: Path) -> None:
    kwargs = _valid_kwargs(tmp_path)
    kwargs["session_pepper_file"] = _secret_file(tmp_path, "session_pepper", "pepper-value")
    settings = Settings(_env_file=None, **kwargs)
    assert settings.session.pepper == "pepper-value"

    kwargs["session_pepper_file"] = tmp_path / "no-such-pepper"
    settings = Settings(_env_file=None, **kwargs)
    assert settings.session.pepper is None


def test_get_settings_is_cached_and_bypassable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Force the fail-fast path deterministically rather than relying on
    # "this checkout's real .env/secrets happen to be unconfigured" — a
    # developer who has set up real local Postgres per the runbook (a
    # gitignored .env pointing POSTGRES_PASSWORD_FILE at a real secret,
    # exactly as intended) would otherwise make this test's outcome
    # depend on ambient machine state rather than the code under test.
    # Explicit os.environ takes priority over .env-file values in
    # pydantic-settings, so this override holds regardless of any local
    # .env.
    monkeypatch.setenv("POSTGRES_PASSWORD_FILE", str(tmp_path / "no-such-secret"))
    get_settings.cache_clear()
    try:
        with pytest.raises(ValidationError):
            get_settings()
    finally:
        get_settings.cache_clear()

    # Bypassing the cache by constructing Settings directly always works.
    direct = Settings(_env_file=None, **_valid_kwargs(tmp_path))
    assert direct.database.password == "hunter2"


def test_real_env_example_documents_extended_fail_fast_fields() -> None:
    """M1.4.2's dotenv contract is 'initial' — M1.6.2 grew it by two fields."""
    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "APP_DEBUG=" in env_example
    assert "SESSION_COOKIE_SECURE=" in env_example


def test_real_data_sources_yaml_still_loads_under_the_settings_default_path() -> None:
    default_path = REPO_ROOT / "config" / "data_sources.yaml"
    assert yaml.safe_load(default_path.read_text(encoding="utf-8")) is not None
