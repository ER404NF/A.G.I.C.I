"""``trading-platform assistant ...``: operator commands for the AI assistant (M10)."""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


def _with_factory[T](work: Callable[[async_sessionmaker[AsyncSession]], Awaitable[T]]) -> T:
    from trading_platform.core.config import get_settings
    from trading_platform.db.engine import create_database_engine
    from trading_platform.db.session import create_session_factory

    settings = get_settings()

    async def _run() -> T:
        engine = create_database_engine(settings)
        try:
            return await work(create_session_factory(engine))
        finally:
            await engine.dispose()

    return asyncio.run(_run())


def _cmd_doctor(args: argparse.Namespace) -> int:
    from trading_platform.assistant.doctor import Context, exit_code, run_doctor
    from trading_platform.core.clock import SystemClock
    from trading_platform.core.config import get_settings

    settings = get_settings()
    now = SystemClock().now()

    async def work(factory: async_sessionmaker[AsyncSession]) -> Any:
        async with factory() as session:
            return await run_doctor(Context(session, settings, now))

    checks = _with_factory(work)
    if args.json:
        report = {
            "checks": [
                {"name": c.name, "state": c.state.value, "detail": c.detail} for c in checks
            ],
            "failed": [c.name for c in checks if c.state.value == "FAIL"],
        }
        print(json.dumps(report, indent=2))
    else:
        print("M10 doctor\n----------")
        for check in checks:
            print(
                f"[{check.state.value}] {check.name}"
                + (f": {check.detail}" if check.detail else "")
            )
    return exit_code(checks)


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    group = subparsers.add_parser("assistant", help="AI assistant operator commands (M10).")
    commands = group.add_subparsers(dest="assistant_command", required=True)
    doctor = commands.add_parser(
        "doctor", help="Check the M10 gates against the code and the stored runs (M10.129)."
    )
    doctor.add_argument("--json", action="store_true", help="Print the report as JSON.")
    doctor.set_defaults(func=_cmd_doctor)
