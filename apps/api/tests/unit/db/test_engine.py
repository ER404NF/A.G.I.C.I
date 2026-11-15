"""M1.7.2/M1.7.3: engine construction, without ever opening a real
connection — no PostgreSQL is available in this environment."""

from pathlib import Path

import pytest

from trading_platform.db.engine import create_database_engine


def _write(tmp_path: Path, name: str, content: str) -> Path:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


@pytest.fixture
async def engine(settings_factory, tmp_path: Path):
    password_file = _write(tmp_path, "postgres_password", "supersecretpw")
    eng = create_database_engine(
        settings_factory(
            postgres_password_file=password_file,
            postgres_host="dbhost",
            postgres_port=5433,
            postgres_db="mydb",
            postgres_user="myuser",
        )
    )
    yield eng
    await eng.dispose()


async def test_engine_uses_the_psycopg_async_dialect(engine) -> None:
    assert engine.url.drivername == "postgresql+psycopg"


async def test_engine_url_reflects_settings(engine) -> None:
    assert engine.url.host == "dbhost"
    assert engine.url.port == 5433
    assert engine.url.database == "mydb"
    assert engine.url.username == "myuser"


async def test_engine_url_never_leaks_the_password_in_str_or_repr(engine) -> None:
    assert "supersecretpw" not in str(engine.url)
    assert "supersecretpw" not in repr(engine.url)


async def test_engine_has_pre_ping_enabled(engine) -> None:
    assert engine.pool._pre_ping is True
