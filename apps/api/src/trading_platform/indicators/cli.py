"""Operator commands for the M06 indicator engine."""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


def _with_factory(work: Any) -> Any:
    from trading_platform.core.config import get_settings
    from trading_platform.db.engine import create_database_engine
    from trading_platform.db.session import create_session_factory

    settings = get_settings()

    async def run() -> Any:
        engine = create_database_engine(settings)
        try:
            return await work(create_session_factory(engine))
        finally:
            await engine.dispose()

    return asyncio.run(run())


def _cmd_doctor(args: argparse.Namespace) -> int:
    from trading_platform.indicators.doctor import (
        Context,
        State,
        exit_code,
        find_repository_root,
        run_doctor,
    )

    async def work(factory: async_sessionmaker[AsyncSession]) -> Any:
        async with factory() as session:
            return await run_doctor(Context(session, find_repository_root()))

    checks = _with_factory(work)
    if args.json:
        print(
            json.dumps(
                {
                    "checks": [
                        {"name": check.name, "state": check.state.value, "detail": check.detail}
                        for check in checks
                    ],
                    "failed": [check.name for check in checks if check.state is State.FAIL],
                },
                indent=2,
            )
        )
    else:
        print("M6 indicators doctor\n--------------------")
        for check in checks:
            suffix = f": {check.detail}" if check.detail else ""
            print(f"[{check.state.value}] {check.name}{suffix}")
    return exit_code(checks)


def register(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    group = subparsers.add_parser("indicators", help="Indicator-engine operator commands (M06).")
    commands = group.add_subparsers(dest="indicators_command", required=True)
    doctor = commands.add_parser("doctor", help="Check the 24 M6.348 indicator gates.")
    doctor.add_argument("--json", action="store_true", help="Print the report as JSON.")
    doctor.set_defaults(func=_cmd_doctor)
