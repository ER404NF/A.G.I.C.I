"""Typed configuration boundary.

Source: spec/milestones/M01.md, section M1.6.1 (Pydantic Settings is the
configuration boundary) and M1.6.2 (fail fast). All runtime configuration
is loaded through the single ``Settings`` object defined here; no other
module may read ``os.environ``/a dotenv value directly.

M1.6.2's fail-fast examples are enforced here, not deferred to first use:
a missing PostgreSQL secret file, an invalid frontend origin, a
non-positive session TTL, ``APP_ENV=production`` with debug enabled or
insecure cookies, and a nonexistent M0 provider registry path all raise
at ``Settings`` construction time.

Provider (M0.5) API-key env vars are intentionally not modeled here yet:
M0 adapters currently take credentials as explicit constructor arguments
(no adapter reads ``os.environ`` — verified by grep), and nothing in M01
wires them through ``Settings`` yet. Tracked in docs/PROGRESS.md rather
than guessed at here. The one exception is the AI assistant's
``NVIDIA_API_KEY`` (M10.5): it is a server-only secret read here, held as a
``SecretStr`` and handed only to the assistant's provider.
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    Field,
    PrivateAttr,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

# apps/api/src/trading_platform/core/config.py -> repo root is 5 parents up.
_REPO_ROOT = Path(__file__).resolve().parents[5]

# The installed desktop app (ADR-0103) has no repository. Its launcher names the two files that
# cannot be found relative to one: the user's own settings file (provider keys saved in the app)
# and the migration scripts. Unset in development, where the repository's own paths apply.
SETTINGS_FILE_VARIABLE = "AGICI_SETTINGS_FILE"
MIGRATIONS_DIR_VARIABLE = "AGICI_MIGRATIONS_DIR"


def _path_from_environment(name: str, default: Path) -> Path:
    raw = os.environ.get(name, "").strip()
    return Path(raw) if raw else default


def settings_file() -> Path:
    """The dotenv file in use: the installed app's settings file or the repo ``.env``."""

    return Path(str(Settings.model_config.get("env_file") or ""))


def writable_settings_file() -> Path:
    """The one dotenv file this server may change: the file the launcher named, and only if it is
    the file in use. The ``.env`` of a checkout belongs to whoever edits it and is never written,
    whatever mode the server believes it is in."""

    named = os.environ.get(SETTINGS_FILE_VARIABLE, "").strip()
    path = settings_file()
    if not named or Path(named) != path or path == _REPO_ROOT / ".env":
        raise RuntimeError(f"{SETTINGS_FILE_VARIABLE} does not name the settings file in use")
    return path


def migrations_dir() -> Path:
    """Where the Alembic scripts are: ``apps/api/migrations``, or the installed app's copy."""

    return _path_from_environment(
        MIGRATIONS_DIR_VARIABLE, Path(__file__).resolve().parents[3] / "migrations"
    )


class DatabaseSettings(BaseModel):
    """PostgreSQL connection settings (M1.6.1), secret-file-backed (M1.6.3)."""

    host: str
    port: int
    db: str
    user: str
    password_file: Path

    _password: str = PrivateAttr()

    @model_validator(mode="after")
    def _load_password(self) -> DatabaseSettings:
        if not self.password_file.is_file():
            raise ValueError(f"POSTGRES_PASSWORD_FILE does not exist: {self.password_file}")
        content = self.password_file.read_text(encoding="utf-8").strip()
        if not content:
            raise ValueError(f"POSTGRES_PASSWORD_FILE is empty: {self.password_file}")
        self._password = content
        return self

    @property
    def password(self) -> str:
        return self._password

    @property
    def dsn(self) -> str:
        return f"postgresql+psycopg://{self.user}:{self.password}@{self.host}:{self.port}/{self.db}"


class SessionSettings(BaseModel):
    """Cookie-session settings (M1.6.1). ``pepper_file`` is optional (M1.6.3)."""

    cookie_name: str
    idle_ttl_seconds: int
    absolute_ttl_seconds: int
    csrf_cookie_name: str
    cookie_secure: bool
    pepper_file: Path | None = None

    _pepper: str | None = PrivateAttr(default=None)

    @field_validator("idle_ttl_seconds", "absolute_ttl_seconds")
    @classmethod
    def _positive_ttl(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("session TTL must be a positive number of seconds")
        return value

    @model_validator(mode="after")
    def _load_pepper(self) -> SessionSettings:
        if self.pepper_file is not None and self.pepper_file.is_file():
            content = self.pepper_file.read_text(encoding="utf-8").strip()
            self._pepper = content or None
        return self

    @model_validator(mode="after")
    def _host_prefix_cookie_requires_secure(self) -> SessionSettings:
        """M1.8.5: a ``__Host-``-prefixed cookie name is meaningless
        without ``Secure`` — browsers silently refuse to set it at all,
        which would make session establishment fail in a confusing way
        rather than fail fast here. The spec's own fix is a *separate*
        cookie name for insecure local development (e.g.
        ``trading_session_dev``), not disabling the prefix check."""
        if self.cookie_name.startswith("__Host-") and not self.cookie_secure:
            raise ValueError(
                "SESSION_COOKIE_NAME uses the '__Host-' prefix, which requires "
                "SESSION_COOKIE_SECURE=true (browsers reject such cookies "
                "otherwise) — use a distinct cookie name (e.g. "
                "'trading_session_dev') for insecure local development instead"
            )
        return self

    @property
    def pepper(self) -> str | None:
        """Optional server-side secret (M1.6.3) — never a substitute for random session IDs."""
        return self._pepper


class DataSettings(BaseModel):
    """M0 data-root and provider-registry paths (M1.6.1)."""

    root: Path
    source_config: Path

    @model_validator(mode="after")
    def _paths_exist(self) -> DataSettings:
        if not self.source_config.is_file():
            raise ValueError(f"DATA_SOURCE_CONFIG does not exist: {self.source_config}")
        if not self.root.is_dir():
            raise ValueError(f"DATA_ROOT is not a directory: {self.root}")
        return self


_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
# a provider's model identifier: letters, digits and . _ : / @ + - (vendor/name:tag), no spaces
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}")


class AiSettings(BaseModel):
    """The AI assistant's provider configuration (M10.1-M10.5, M10.55).

    The model is configuration, never a constant in domain code. ``api_key`` is server-only: it
    is a ``SecretStr`` (it prints as asterisks) and nothing returns it through any API.
    """

    provider: Literal["nvidia_nim", "fake"]
    model: str
    model_fast: str
    model_deep: str
    base_url: str
    api_key: SecretStr | None
    request_timeout_seconds: float

    @property
    def configured(self) -> bool:
        """A real provider with its key: the only state in which a turn can reach a model. The
        scripted test provider is never "a model". Whether the key works is unknown until a call."""

        return self.provider == "nvidia_nim" and self.api_key is not None

    @model_validator(mode="after")
    def _valid(self) -> AiSettings:
        for name, value in (
            ("AI_MODEL", self.model),
            ("AI_MODEL_FAST", self.model_fast),
            ("AI_MODEL_DEEP", self.model_deep),
        ):
            if _MODEL_ID.fullmatch(value) is None:
                raise ValueError(f"{name} is not a model identifier (no spaces): {value!r}")
        parsed = urlsplit(self.base_url)
        local = (parsed.hostname or "") in _LOCAL_HOSTS
        if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
            raise ValueError("AI_BASE_URL must be https (http only for a local server)")
        if not parsed.netloc or parsed.username or parsed.password or parsed.query:
            raise ValueError("AI_BASE_URL is a plain address with no credentials or query")
        return self


class ObservabilitySettings(BaseModel):
    """Observability toggles (M1.6.1)."""

    otel_enabled: bool = False


class Settings(BaseSettings):
    """The single typed configuration boundary (M1.6.1).

    Loads from process environment first, then ``.env`` at the repo root
    (matching ``.env.example``, M1.4.2). Unrelated environment variables
    (OS/CI noise, M0 provider credentials not yet wired here) are ignored
    rather than rejected — unlike the M0 canonical contracts'
    ``extra="forbid"``, a strict boundary here would make the process
    unable to start under a normal, variable-polluted shell.
    """

    model_config = SettingsConfigDict(
        env_file=str(_path_from_environment(SETTINGS_FILE_VARIABLE, _REPO_ROOT / ".env")),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_name: str = "trading-platform"
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    app_log_level: str = "INFO"
    # Vite binds 127.0.0.1:5173 explicitly (apps/web/vite.config.ts) and
    # Playwright uses the same origin, so that is the browser's real
    # `Origin` in development. A `localhost` default made every
    # state-changing request fail M1.8.7's Origin check (found by the first
    # real-browser E2E run); keep this in sync with vite.config.ts.
    app_frontend_origin: str = "http://127.0.0.1:5173"
    app_debug: bool = False

    # ADR-0103: the installed desktop app. One loopback origin serves the web build and the API.
    # The launcher sets these; nothing else turns desktop mode on.
    desktop_mode: bool = False
    desktop_web_root: Path | None = None
    # SHA-256 of the one-time token that allows creating the first owner (never the token itself)
    desktop_owner_token_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    # Written by the launcher when the user starts "reset password"; used up by one reset
    desktop_reset_file: Path | None = None

    # Coinbase's terms do not fit an app given to the public: off unless whoever runs this from
    # source turns it on for themselves. The installed app cannot turn it on at all.
    market_data_coinbase_enabled: bool = False

    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    postgres_db: str = "trading_platform"
    postgres_user: str = "trading_platform"
    postgres_password_file: Path = Field(
        default_factory=lambda: _REPO_ROOT / "secrets" / "postgres_password"
    )

    session_cookie_name: str = "__Host-trading_session"
    session_idle_ttl_seconds: int = 1800
    session_absolute_ttl_seconds: int = 43200
    csrf_cookie_name: str = "trading_csrf"
    session_cookie_secure: bool = True
    # M1.22: "5 failed login attempts / 5 minutes" is a project default
    # and "must remain configurable".
    login_rate_limit_max_attempts: int = Field(default=5, gt=0)
    login_rate_limit_window_seconds: int = Field(default=300, gt=0)
    # M1.14: server heartbeat cadence on the system WebSocket.
    ws_heartbeat_interval_seconds: int = Field(default=30, gt=0)
    # M9.27: how often the API looks for newly written market events to push over the system
    # WebSocket. 0 turns live delivery off (the page then only polls the REST API).
    news_live_event_poll_seconds: float = Field(default=0.25, ge=0)
    # ADR-0105: the physical-exposure collector inside the API process. It contacts nothing until
    # the user turns the feature on; this setting keeps it from starting at all.
    exposure_collector_enabled: bool = True
    # M1.15: worker polling / lease / shutdown timings.
    worker_poll_interval_seconds: float = Field(default=1.0, gt=0)
    job_lease_seconds: float = Field(default=60.0, gt=0)
    worker_shutdown_grace_seconds: float = Field(default=10.0, gt=0)
    session_pepper_file: Path | None = Field(
        default_factory=lambda: _REPO_ROOT / "secrets" / "session_pepper"
    )

    # M4.145: local quota for the market-data Parquet tree (warn at 85%, backfill stops at 100%).
    # 50 is the spec's own example value; the spec says exact thresholds are configurable.
    market_data_max_local_gb: int = Field(default=50, gt=0)
    # M4.62 (CLOSEOUT 04-08): "configurable disk cap" for the raw provider artifacts under
    # data/raw/market_data. The spec gives no number for them; 10 is this project's own default.
    market_data_raw_max_local_gb: int = Field(default=10, gt=0)

    # M4.66-M4.67 (CLOSEOUT 04-03): the always-on live runtime inside the API process. It only
    # holds a provider connection while a browser wants a stream (refcounted), and closes it again
    # `idle_close_seconds` after the last subscriber leaves. `max_symbols` is the application's
    # own ceiling per provider (M4.16: Alpaca Basic allows 30, the application keeps 28).
    market_data_live_enabled: bool = True
    market_data_live_max_symbols: int = Field(default=28, ge=1, le=1000)
    market_data_live_idle_close_seconds: float = Field(default=30.0, ge=0)
    # M4.18 / M4.21 (CLOSEOUT 04-04): how often the live owner looks for disconnect / sequence
    # gaps that are due for repair through REST. The repair itself is a queued job with backoff.
    market_data_gap_scan_seconds: float = Field(default=60.0, ge=1)

    data_root: Path = Field(default_factory=lambda: _REPO_ROOT / "data")
    data_source_config: Path = Field(
        default_factory=lambda: _REPO_ROOT / "config" / "data_sources.yaml"
    )

    otel_enabled: bool = False

    # M10.1-M10.5, M10.55: the AI assistant's provider. The model name is configuration only; the
    # key is server-only (a missing key means "AI not connected", never an error at start-up).
    ai_provider: Literal["nvidia_nim", "fake"] = "nvidia_nim"
    ai_model: str = "nvidia/nemotron-3.5-lightning-30b-a3b"
    ai_model_fast: str | None = None
    ai_model_deep: str | None = None
    ai_base_url: str = "https://integrate.api.nvidia.com/v1"
    ai_request_timeout_seconds: float = Field(default=120.0, gt=0, le=600)
    nvidia_api_key: SecretStr | None = None

    _database: DatabaseSettings = PrivateAttr()
    _session: SessionSettings = PrivateAttr()
    _data: DataSettings = PrivateAttr()
    _observability: ObservabilitySettings = PrivateAttr()
    _ai: AiSettings = PrivateAttr()

    @field_validator(
        "postgres_password_file",
        "session_pepper_file",
        "data_root",
        "data_source_config",
        mode="after",
    )
    @classmethod
    def _relative_paths_start_at_the_repository_root(cls, value: Path | None) -> Path | None:
        """
        ``.env.example`` writes ``./secrets/...``, ``./data`` and ``./config/...``: paths relative
        to the repository root, where ``.env`` lives. Left alone they would resolve against the
        working directory, so ``uv run --directory apps/api alembic upgrade head`` (the bootstrap
        script's own step) looked for ``apps/api/config/data_sources.yaml`` on a clean checkout.
        """

        if value is None or value.is_absolute():
            return value
        return _REPO_ROOT / value

    @field_validator("nvidia_api_key", mode="before")
    @classmethod
    def _blank_key_is_no_key(cls, value: object) -> object:
        """``NVIDIA_API_KEY=`` in a copied ``.env.example`` means "not configured"."""

        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("app_frontend_origin")
    @classmethod
    def _valid_origin(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"APP_FRONTEND_ORIGIN is not a valid http(s) origin: {value!r}")
        return value

    @model_validator(mode="after")
    def _fail_fast_and_build_groups(self) -> Settings:
        if self.app_env == "production" and self.app_debug:
            raise ValueError("APP_DEBUG must not be enabled when APP_ENV=production")
        if self.desktop_mode:
            self._check_desktop_mode()
            self.market_data_coinbase_enabled = False
        # The desktop app is plain HTTP on this computer's loopback address, where there is no
        # certificate to make a Secure cookie possible (ADR-0103); everything else needs one.
        elif self.app_env == "production" and not self.session_cookie_secure:
            raise ValueError("SESSION_COOKIE_SECURE must not be disabled when APP_ENV=production")
        if self.app_env == "production" and self.ai_provider == "fake":
            raise ValueError("AI_PROVIDER=fake is for tests and development, not production")

        self._database = DatabaseSettings(
            host=self.postgres_host,
            port=self.postgres_port,
            db=self.postgres_db,
            user=self.postgres_user,
            password_file=self.postgres_password_file,
        )
        self._session = SessionSettings(
            cookie_name=self.session_cookie_name,
            idle_ttl_seconds=self.session_idle_ttl_seconds,
            absolute_ttl_seconds=self.session_absolute_ttl_seconds,
            csrf_cookie_name=self.csrf_cookie_name,
            cookie_secure=self.session_cookie_secure,
            pepper_file=self.session_pepper_file,
        )
        self._data = DataSettings(root=self.data_root, source_config=self.data_source_config)
        self._observability = ObservabilitySettings(otel_enabled=self.otel_enabled)
        self._ai = AiSettings(
            provider=self.ai_provider,
            model=self.ai_model,
            model_fast=self.ai_model_fast or self.ai_model,
            model_deep=self.ai_model_deep or self.ai_model,
            base_url=self.ai_base_url,
            api_key=self.nvidia_api_key,
            request_timeout_seconds=self.ai_request_timeout_seconds,
        )
        return self

    def _check_desktop_mode(self) -> None:
        if self.app_host != "127.0.0.1":
            raise ValueError("DESKTOP_MODE requires APP_HOST=127.0.0.1 (this computer only)")
        if self.app_frontend_origin != f"http://127.0.0.1:{self.app_port}":
            raise ValueError(
                "DESKTOP_MODE requires APP_FRONTEND_ORIGIN to be the app's own address"
            )
        if self.desktop_web_root is None or not (self.desktop_web_root / "index.html").is_file():
            raise ValueError(f"DESKTOP_WEB_ROOT has no index.html: {self.desktop_web_root}")

    @property
    def database(self) -> DatabaseSettings:
        return self._database

    @property
    def session(self) -> SessionSettings:
        return self._session

    @property
    def data(self) -> DataSettings:
        return self._data

    @property
    def observability(self) -> ObservabilitySettings:
        return self._observability

    @property
    def ai(self) -> AiSettings:
        return self._ai


# Providers whose terms do not allow an app given to the public, or are not settled yet. The
# installed app behaves as if these keys did not exist, wherever they were set, and offers no form
# for them (``meta/provider_keys.py``, ``meta/setup_check.py``). To allow one again, take its names
# out of this set: nothing else has to change. A checkout run from source is not affected.
# The SEC address is here because the SEC list only adds details to stocks that Nasdaq's lists
# created, and those are off there: the app would ask for an address and give nothing for it.
OFF_IN_DESKTOP_APP = frozenset(
    {
        "ALPACA_API_KEY_ID",
        "ALPACA_API_SECRET_KEY",
        "FRED_API_KEY",
        "SEC_USER_AGENT_CONTACT_EMAIL",
    }
)


def _off(name: str) -> bool:
    # the launcher's own variable: the user's settings file is not asked
    desktop = os.environ.get("DESKTOP_MODE", "").strip().lower() in ("true", "1")
    return desktop and name in OFF_IN_DESKTOP_APP


def provider_credentials_present(names: Sequence[str]) -> dict[str, bool]:
    """For each environment-variable *name*, whether a non-empty value is
    configured — in the process environment or the repo ``.env``.

    Returns only booleans. The values never leave this function, which is
    what lets the public capability endpoint say "credentials: configured"
    without being able to leak them (M2.114). Kept here because this module
    is the one place allowed to read the environment/dotenv (M1.6.1).
    """

    dotenv = _read_dotenv(settings_file())
    return {
        name: not _off(name)
        and bool((os.environ.get(name) or "").strip() or dotenv.get(name, "").strip())
        for name in names
    }


def read_provider_credentials(names: Sequence[str]) -> dict[str, SecretStr]:
    """The non-empty values of the named variables (process environment first, then the repo
    ``.env``, the same order as ``provider_credentials_present``), each held as a ``SecretStr``
    so an accidental print or log shows asterisks. Names with no value are left out.

    Only server-side adapters call this, to put a key in a request header or a login message. The
    values never go into a response, a log line, an error, or anything an AI component can see.
    """

    dotenv = _read_dotenv(settings_file())
    found: dict[str, SecretStr] = {}
    for name in names:
        if _off(name):
            continue
        value = (os.environ.get(name) or "").strip() or dotenv.get(name, "").strip()
        if value:
            found[name] = SecretStr(value)
    return found


def sec_user_agent() -> str | None:
    """The SEC's required declared User-Agent: ``<app name> <contact email>`` (M0 registry,
    ``auth_type: user_agent_declaration``). These two values are public identification, not
    secrets; returns None when either is unset so the caller can refuse to contact the SEC."""

    dotenv = _read_dotenv(settings_file())

    def _value(name: str) -> str:
        return "" if _off(name) else (os.environ.get(name) or dotenv.get(name) or "").strip()

    app_name, contact = _value("SEC_USER_AGENT_APP_NAME"), _value("SEC_USER_AGENT_CONTACT_EMAIL")
    return f"{app_name} {contact}" if app_name and contact else None


def _read_dotenv(path: Path) -> dict[str, str]:
    """Minimal ``KEY=VALUE`` reader (comments and blank lines skipped, one
    layer of surrounding quotes removed). Deliberately tiny: it only feeds
    the presence check above, and avoids a direct dependency on
    python-dotenv (a transitive dependency of pydantic-settings)."""

    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip().removeprefix("export ").strip()] = value
    return values


@lru_cache
def get_settings() -> Settings:
    """Process-wide cached settings loader (M1.6.1).

    Tests bypass the cache by constructing ``Settings(...)`` directly, or
    by calling ``get_settings.cache_clear()``.
    """

    return Settings()
