"""The M06 doctor inspects the real migrated indicator-layout tables."""

from __future__ import annotations

from tests.integration.conftest import Factory
from trading_platform.indicators.doctor import (
    Context,
    State,
    check_layout_schema_api,
    find_repository_root,
)


async def test_doctor_finds_the_complete_indicator_layout_schema(factory: Factory) -> None:
    async with factory() as session:
        result = await check_layout_schema_api(Context(session, find_repository_root()))
    assert result.state is State.PASS
    assert "migrated owner/versioned layouts" in result.detail
