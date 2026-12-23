"""The drawings doctor inspects the real migrated chart_drawings table."""

from __future__ import annotations

from tests.integration.conftest import Factory
from trading_platform.drawings.doctor import (
    Context,
    State,
    check_db_migration,
    find_repository_root,
)


async def test_doctor_finds_the_complete_chart_drawings_schema(factory: Factory) -> None:
    async with factory() as session:
        result = await check_db_migration(Context(session, find_repository_root()))
    assert result.state is State.PASS
    assert "20 required columns" in result.detail
