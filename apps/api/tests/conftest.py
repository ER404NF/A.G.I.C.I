"""Shared pytest fixtures (M1.3's tree reserves this file at
``apps/api/tests/conftest.py``).

Most test files that need a real, validly-constructed ``Settings``
object were duplicating the same ``_settings(tmp_path, **overrides)``/
``_write(tmp_path, name, content)`` helper pair (found identically, or
near-identically, in ``test_main.py``, ``test_cli.py``,
``test_http_client.py``, ``test_engine.py``, ``test_service.py``,
``test_telemetry.py``, and others). This consolidates that pattern
into one fixture so new test files don't need to re-invent it, and
existing ones no longer duplicate it.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from tests.checkout_guard import checkout_settings_stay_untouched  # noqa: F401
from trading_platform.core.config import Settings, get_settings

if sys.platform == "win32":
    # psycopg's async mode cannot run on Windows's default ProactorEventLoop
    # (same reason cli.main()/migrations/env.py set this); the DB-backed
    # integration tests need it before pytest-asyncio creates any loop.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

REPO_ROOT = Path(__file__).resolve().parents[3]


def write_secret_file(tmp_path: Path, name: str, content: str) -> Path:
    """Write a throwaway secret-shaped file under ``tmp_path`` (never
    the real ``secrets/`` directory) and return its path."""

    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


@pytest.fixture
def settings_factory(tmp_path: Path) -> Callable[..., Settings]:
    """Returns a callable that builds a real, validly-constructed
    ``Settings`` object against a throwaway ``tmp_path`` — a real
    secret file, ``data_root``/``data_source_config`` pointed at real,
    valid values, and ``_env_file=None`` so the real repo's ``.env``
    (if any) is never read. Pass keyword overrides for the fields a
    specific test cares about, e.g.
    ``settings_factory(app_env="production", otel_enabled=True)``.
    """

    def _build(**overrides: object) -> Settings:
        kwargs: dict[str, object] = {
            "_env_file": None,
            "postgres_password_file": write_secret_file(tmp_path, "postgres_password", "x"),
            "data_root": tmp_path,
            "data_source_config": REPO_ROOT / "config" / "data_sources.yaml",
            # no test wants a poller running in the background unless it builds one itself
            "news_live_event_poll_seconds": 0,
            # nor a live provider runtime (and its database lease) unless a test builds one itself
            "market_data_live_enabled": False,
            "exposure_collector_enabled": False,
        }
        kwargs.update(overrides)
        return Settings(**kwargs)

    return _build


@pytest.fixture
def coinbase_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Coinbase as a checkout run from source may use it. It is off by default and can never be on
    in the installed app (tests/unit/data_sources/test_coinbase_off.py)."""

    monkeypatch.setenv("MARKET_DATA_COINBASE_ENABLED", "true")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def no_alpaca_keys(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Alpaca's two key variables are absent, whatever this machine's environment or ``.env``
    holds: the settings read an empty file instead of the repository's. A test that depends on
    whether the Alpaca adapter can be built must not depend on whose keys are on the host."""

    try:  # the repository's file may say where the database password is: keep that one fact
        password_file = str(get_settings().database.password_file.resolve())
    except ValueError:  # no usable settings here: nothing to keep
        pass
    else:
        monkeypatch.setenv("POSTGRES_PASSWORD_FILE", password_file)
    empty = tmp_path / "no-alpaca-keys.env"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setitem(Settings.model_config, "env_file", str(empty))
    for name in ("ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY", "TIINGO_API_KEY"):
        monkeypatch.delenv(name, raising=False)
