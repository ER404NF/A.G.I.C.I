"""``trading-platform`` CLI entrypoint (M1.47/M1.48).

Source: spec/milestones/M01.md, M1.47 (Backend command surface) and
M1.48 (`doctor` output contract).

Implements all 7 required subcommands plus the optional `doctor`:
``api``, ``worker``, ``config-check``, ``data-source-check``,
``db-check``, ``create-owner``, ``export-openapi``, ``doctor``.
``create-owner`` (M1.8.3) and ``worker`` (M1.15.5) are real: a live
local PostgreSQL (matching M1.2.1's pin) exists in this environment,
the initial migration has been run against it, and `users`,
`audit_events` and `jobs` are real tables.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.core.config import Settings, get_settings
from trading_platform.data_sources.config_loader import load_registry_from_yaml

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from trading_platform.core.clock import Clock

_M0_PROVIDER_CREDENTIAL_ENV_VARS = (
    "ALPACA_API_KEY_ID",
    "ALPACA_API_SECRET_KEY",
    "FRED_API_KEY",
    "TWELVE_DATA_API_KEY",
    "BLS_REGISTRATION_KEY",
    "BEA_API_KEY",
    "EIA_API_KEY",
    "MKK_API_KEY",
    "SEC_USER_AGENT_CONTACT_EMAIL",
)


def _cmd_config_check(args: argparse.Namespace) -> int:
    try:
        settings = get_settings()
    except Exception as exc:
        print(f"FAIL: configuration invalid: {exc}")
        return 1
    print(f"PASS: configuration loaded (APP_ENV={settings.app_env})")
    return 0


def _cmd_data_source_check(args: argparse.Namespace) -> int:
    settings = get_settings()
    try:
        registry = load_registry_from_yaml(settings.data.source_config)
    except Exception as exc:
        print(f"FAIL: M0 registry did not load: {exc}")
        return 1
    print(f"PASS: M0 registry loaded ({len(registry)} definitions)")
    return 0


_DB_CHECK_TIMEOUT_SECONDS = 5.0


async def _check_database_reachable(settings: Settings) -> tuple[bool, str]:
    """Never hangs: a firewall/network that silently drops packets
    (observed in this sandbox — see the CLI's own module docstring on
    the Windows event-loop fix) would otherwise block indefinitely
    instead of failing fast like a refused connection does."""

    from sqlalchemy import text

    from trading_platform.db.engine import create_database_engine

    engine = create_database_engine(settings)
    try:

        async def _probe() -> None:
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))

        await asyncio.wait_for(_probe(), timeout=_DB_CHECK_TIMEOUT_SECONDS)
        return True, "reachable"
    except TimeoutError:
        return False, f"timed out after {_DB_CHECK_TIMEOUT_SECONDS:.0f}s"
    except Exception as exc:  # pragma: no cover - exact driver error varies
        return False, str(exc).splitlines()[0]
    finally:
        await engine.dispose()


async def _check_migration_head(settings: Settings) -> tuple[bool, str]:
    """Compares the DB's actual ``alembic_version`` row against the
    script directory's real head revision (shared with the readiness
    probe via ``db/migration_status.py``)."""

    from trading_platform.db.engine import create_database_engine
    from trading_platform.db.migration_status import check_migration_head

    engine = create_database_engine(settings)
    try:
        return await check_migration_head(engine, timeout_seconds=_DB_CHECK_TIMEOUT_SECONDS)
    finally:
        await engine.dispose()


async def _check_owner_account(settings: Settings) -> tuple[bool, str]:
    """A real ``SELECT ... WHERE is_owner`` query — the follow-up
    ``_cmd_doctor`` flagged as "no users-table query built," now that a
    real ``users`` table exists to query."""

    from sqlalchemy import select

    from trading_platform.db.engine import create_database_engine
    from trading_platform.db.models import User

    engine = create_database_engine(settings)
    try:

        async def _query() -> bool:
            async with engine.connect() as connection:
                result = await connection.execute(
                    select(User.id).where(User.is_owner.is_(True)).limit(1)
                )
                return result.first() is not None

        exists = await asyncio.wait_for(_query(), timeout=_DB_CHECK_TIMEOUT_SECONDS)
    except TimeoutError:
        return False, f"timed out after {_DB_CHECK_TIMEOUT_SECONDS:.0f}s"
    except Exception as exc:  # pragma: no cover - exact driver error varies
        return False, str(exc).splitlines()[0]
    finally:
        await engine.dispose()

    return (True, "configured") if exists else (False, "none configured — run create-owner")


def _cmd_db_check(args: argparse.Namespace) -> int:
    settings = get_settings()
    ok, detail = asyncio.run(_check_database_reachable(settings))
    print(f"{'PASS' if ok else 'FAIL'}: database {detail}")
    return 0 if ok else 1


# NIST SP 800-63B §5.1.1.2 minimum length for user-chosen memorized
# secrets. M1.8.3 step 2 says only "validate minimum policy" without a
# number; this is the standard authority the OWASP references M1.8.2
# already cites for password handling would point to for the "how
# long" question specifically (OWASP's Storage cheat sheet, cited
# there, covers hashing — not length policy).
_MIN_PASSWORD_LENGTH = 8


async def _create_owner(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    email: str,
    password: str,
    recover: bool,
    clock: Clock,
) -> tuple[bool, str]:
    """The DB-interacting core of ``create-owner`` (M1.8.3), factored
    out from ``_cmd_create_owner`` and taking ``session_factory``
    explicitly — the same dependency-injection shape
    ``db/session.py``'s own ``get_db_session`` already uses, so this
    can be exercised with a fake session factory in tests instead of
    needing a real database, and reused if a future HTTP-free
    recovery path ever needs the same logic."""

    import uuid

    from sqlalchemy import select, update
    from sqlalchemy.exc import IntegrityError

    from trading_platform.audit.repository import AuditRepository
    from trading_platform.audit.service import AuditEventName, build_audit_event
    from trading_platform.core.security import hash_password
    from trading_platform.db.models import AuthSession, User

    async with session_factory() as session:
        existing = await session.execute(select(User.id).where(User.is_owner.is_(True)).limit(1))
        if existing.first() is not None and not recover:
            return False, "an owner account already exists (pass --recover to create another)"

        now = clock.now()
        new_user = User(
            id=uuid.uuid4(),
            email=email,
            password_hash=hash_password(password),
            is_active=True,
            is_owner=True,
            updated_at=now,
        )
        session.add(new_user)
        try:
            await session.flush()
        except IntegrityError:
            await session.rollback()
            if not recover:
                return False, f"a user with email {email} already exists"
            # Recovery for an existing account (e.g. a forgotten password):
            # reset its password, make sure it is an active owner, and
            # revoke every session it had — a lost password may mean a
            # lost/compromised browser too.
            existing_user = (
                await session.execute(select(User).where(User.email == email))
            ).scalar_one_or_none()
            if existing_user is None:  # vanished between the two statements
                return False, f"a user with email {email} already exists"
            existing_user.password_hash = hash_password(password)
            existing_user.is_owner = True
            existing_user.is_active = True
            existing_user.updated_at = now
            await session.execute(
                update(AuthSession)
                .where(AuthSession.user_id == existing_user.id, AuthSession.revoked_at.is_(None))
                .values(revoked_at=now)
            )
            AuditRepository(session).add(
                build_audit_event(
                    AuditEventName.OWNER_RECOVERED,
                    occurred_at=now,
                    outcome="success",
                    severity="warning",
                    actor_type="cli",
                    actor_user_id=existing_user.id,
                    resource_type="user",
                    resource_id=str(existing_user.id),
                    metadata={"email": email},
                )
            )
            await session.commit()
            return True, f"owner account recovered ({email}); its sessions were revoked"

        # M1.8.3 step 6: "emit audit event with no password content" —
        # build_audit_event never receives the password or its hash,
        # only the new user's id/email.
        AuditRepository(session).add(
            build_audit_event(
                AuditEventName.OWNER_CREATED,
                occurred_at=now,
                outcome="success",
                severity="info",
                actor_type="cli",
                actor_user_id=new_user.id,
                resource_type="user",
                resource_id=str(new_user.id),
                metadata={"email": email},
            )
        )
        await session.commit()

    return True, f"owner account created ({email})"


def _cmd_create_owner(args: argparse.Namespace) -> int:
    """M1.8.3: no public `/register` endpoint — the only way to create
    the (or an additional recovery) owner account is this command,
    run directly against the database, never over HTTP."""

    import getpass

    from trading_platform.core.clock import SystemClock
    from trading_platform.db.engine import create_database_engine
    from trading_platform.db.session import create_session_factory

    settings = get_settings()
    email = args.email.strip().lower()

    password = getpass.getpass("Password: ")
    if len(password) < _MIN_PASSWORD_LENGTH:
        print(f"FAIL: password must be at least {_MIN_PASSWORD_LENGTH} characters")
        return 1
    if password != getpass.getpass("Confirm password: "):
        print("FAIL: passwords do not match")
        return 1

    async def _run() -> tuple[bool, str]:
        engine = create_database_engine(settings)
        try:
            session_factory = create_session_factory(engine)
            return await _create_owner(
                session_factory,
                email=email,
                password=password,
                recover=args.recover,
                clock=SystemClock(),
            )
        finally:
            await engine.dispose()

    ok, detail = asyncio.run(_run())
    print(f"{'PASS' if ok else 'FAIL'}: {detail}")
    return 0 if ok else 1


def _cmd_worker(args: argparse.Namespace) -> int:
    """M1.15.5: the background worker process. SIGINT/SIGTERM (and
    SIGBREAK on Windows) request a graceful stop: no new jobs are
    claimed and the current one is finished or released per
    ``jobs/worker.py``'s policy (M1.40). ``signal.signal`` rather than
    ``loop.add_signal_handler`` because the latter is unsupported on
    Windows's selector loop."""

    import signal

    from trading_platform.core.clock import SystemClock
    from trading_platform.core.logging import configure_logging
    from trading_platform.db.engine import create_database_engine
    from trading_platform.db.session import create_session_factory
    from trading_platform.jobs.worker import Worker, WorkerConfig

    settings = get_settings()
    configure_logging(settings)

    async def _run() -> None:
        engine = create_database_engine(settings)
        try:
            worker = Worker(
                session_factory=create_session_factory(engine),
                clock=SystemClock(),
                config=WorkerConfig(
                    poll_interval_seconds=settings.worker_poll_interval_seconds,
                    lease_seconds=settings.job_lease_seconds,
                    shutdown_grace_seconds=settings.worker_shutdown_grace_seconds,
                ),
            )
            stop = asyncio.Event()
            loop = asyncio.get_running_loop()

            def _request_stop(*_: object) -> None:
                loop.call_soon_threadsafe(stop.set)

            for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
                signum = getattr(signal, name, None)
                if signum is not None:
                    signal.signal(signum, _request_stop)
            await worker.run(stop)
        finally:
            await engine.dispose()

    asyncio.run(_run())
    return 0


def _cmd_export_openapi(args: argparse.Namespace) -> int:
    from trading_platform.main import create_app

    app = create_app(get_settings())
    schema = app.openapi()
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(schema, indent=2), encoding="utf-8")
    print(f"PASS: wrote OpenAPI schema to {out_path}")
    return 0


def _cmd_api(args: argparse.Namespace) -> int:
    """M1.39: exactly one API worker process in local development —
    deliberately never passes `workers=` to uvicorn (its default is a
    single process). Rate limiting (M1.22) is in-process, no
    WebSocket registry or job queue exists yet, and session state
    isn't DB-backed yet either — every item M1.39 requires be
    confirmed before increasing worker count is still unmet, so no
    `--workers` CLI flag is exposed. Revisit this once M1.7/M1.8/M1.15
    land and each of that checklist can be answered "yes"."""
    import uvicorn

    uvicorn.run(
        "trading_platform.main:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
        # M1.7.2 uses psycopg's async mode, which cannot run on
        # Windows's ProactorEventLoop (same issue as db-check/doctor,
        # see main()'s policy fix below). uvicorn's own "auto"/"asyncio"
        # loop factories *hardcode* ProactorEventLoop on win32
        # regardless of the ambient event-loop policy — verified by
        # reading uvicorn's own source. "none" is the one loop setting
        # that skips uvicorn's factory and lets asyncio.run() fall back
        # to whatever policy main() already set, which does respect it
        # (verified directly: WindowsSelectorEventLoopPolicy + loop_factory=None
        # produces a real _WindowsSelectorEventLoop). Only matters on
        # win32; harmless elsewhere.
        loop="none" if sys.platform == "win32" else "auto",
    )
    return 0


async def _m3_doctor_checks(settings: Settings) -> list[tuple[str, bool | None, str]]:
    """M3.26 diagnostics. Each line is a real query: an empty universe is INFO (nothing wrong,
    nothing imported yet), a missing extension/table is FAIL, and sources that are not built
    yet say so instead of pretending to pass."""

    from datetime import UTC, datetime

    from sqlalchemy import func, select, text

    from trading_platform.db.engine import create_database_engine
    from trading_platform.instruments.build_id import current_build_id
    from trading_platform.instruments.enums import IngestStatus
    from trading_platform.instruments.models import (
        Instrument,
        InstrumentSearchDocument,
        SourceSnapshot,
    )

    results: list[tuple[str, bool | None, str]] = []
    engine = create_database_engine(settings)
    try:
        async with engine.connect() as connection:
            for extension in ("pg_trgm", "unaccent"):
                present = (
                    await connection.execute(
                        text("SELECT 1 FROM pg_extension WHERE extname = :n"), {"n": extension}
                    )
                ).first()
                results.append(
                    (extension, present is not None, "installed" if present else "missing")
                )
            for table, label in (
                ("instruments", "Instrument schema"),
                ("instrument_search_documents", "Search schema"),
                ("watchlists", "Watchlist schema"),
            ):
                exists = (
                    await connection.execute(text("SELECT to_regclass(:t)"), {"t": table})
                ).scalar_one()
                results.append((label, exists is not None, table if exists else f"{table} missing"))
        async with AsyncSession(engine) as session:
            instruments = (
                await session.execute(select(func.count()).select_from(Instrument))
            ).scalar_one()
            documents = (
                await session.execute(select(func.count()).select_from(InstrumentSearchDocument))
            ).scalar_one()
            if instruments == 0:
                results.append(("Search projection", None, "no instruments imported yet"))
            else:
                results.append(
                    (
                        "Search projection",
                        instruments == documents,
                        f"{documents} documents / {instruments} instruments"
                        + ("" if instruments == documents else " (run rebuild-search-index)"),
                    )
                )
            now = datetime.now(UTC)
            for label, source_ids in (
                ("Nasdaq snapshots", ("nasdaq_listed", "nasdaq_other_listed")),
                ("ISO MIC registry", ("iso_mic",)),
                ("SEC ticker map", ("sec_company_tickers_exchange",)),
                ("Coinbase products", ("coinbase_public_products",)),
                ("ECB reference pairs", ("ecb_fx_reference_series",)),
                ("Treasury securities", ("treasury_auctions",)),
                ("KAP manual snapshot", ("kap_bist_companies",)),
            ):
                parts: list[str] = []
                missing = False
                for source_id in source_ids:
                    latest = (
                        await session.execute(
                            select(SourceSnapshot.retrieved_at)
                            .where(
                                SourceSnapshot.source_id == source_id,
                                SourceSnapshot.ingest_status.in_(
                                    (IngestStatus.STAGED.value, IngestStatus.RECONCILED.value)
                                ),
                            )
                            .order_by(SourceSnapshot.retrieved_at.desc())
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if latest is None:
                        missing = True
                        parts.append(f"{source_id}: none")
                    else:
                        age = (now - latest).days
                        stale = source_id == "kap_bist_companies" and age > 14
                        parts.append(
                            f"{source_id}: {age}d old"
                            + (" (weekly target: refresh it)" if stale else "")
                        )
                        missing = missing or stale
                results.append(
                    (
                        label,
                        None if missing else True,
                        "; ".join(parts)
                        + (
                            (
                                " (manual: instrument-master import-kap / import-kap-csv)"
                                if label == "KAP manual snapshot"
                                else " (run instrument-master refresh)"
                            )
                            if missing
                            else ""
                        ),
                    )
                )
            results.append(("Master build ID", True, await current_build_id(session)))
    finally:
        await engine.dispose()
    results.append(
        (
            "Nasdaq funds",
            None,
            "nasdaq_mfunds: allowed only in LOCAL_PERSONAL mode; its file is not published "
            "(re-test: instrument-master refresh --source nasdaq_mfunds)",
        )
    )
    return results


def _cmd_doctor(args: argparse.Namespace) -> int:
    """M1.48's exact report shape. Every line is a real check — a line
    this environment cannot verify (no PostgreSQL) reports FAIL/INFO
    honestly, never a fabricated PASS.
    """

    lines: list[str] = []
    overall_ok = True

    def report(label: str, ok: bool | None, detail: str) -> None:
        nonlocal overall_ok
        status = "PASS" if ok else ("INFO" if ok is None else "FAIL")
        if ok is False:
            overall_ok = False
        lines.append(f"{label + ':':<22}{status} {detail}")

    report(
        "Python",
        True,
        f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
    )

    try:
        settings = get_settings()
    except Exception as exc:
        report("Environment", False, f"configuration invalid: {exc}")
        print("Trading Platform Doctor\n-----------------------")
        print("\n".join(lines))
        print(f"{'Overall:':<22}FAIL")
        return 1

    report("Environment", True, settings.app_env)

    db_ok, db_detail = asyncio.run(_check_database_reachable(settings))
    report("PostgreSQL", db_ok, db_detail)

    if db_ok:
        head_ok, head_detail = asyncio.run(_check_migration_head(settings))
        report("Migration head", head_ok, head_detail)
        owner_ok, owner_detail = asyncio.run(_check_owner_account(settings))
        # M1.48's own example shows "Owner account: PASS configured" —
        # no owner yet is informational (run create-owner), not a
        # doctor-failing condition on a freshly migrated database.
        report("Owner account", True if owner_ok else None, owner_detail)
        try:
            for label, ok, detail in asyncio.run(_m3_doctor_checks(settings)):
                report(label, ok, detail)
        except Exception as exc:  # noqa: BLE001 - a broken check must not hide the rest
            report("Instrument master", False, f"checks failed: {type(exc).__name__}")
    else:
        report("Migration head", False, "no database connection")
        report("Owner account", False, "no database connection")

    try:
        data_root_ok = settings.data.root.is_dir()
    except Exception:
        data_root_ok = False
    report("Data root", data_root_ok, str(settings.data.root))

    try:
        registry = load_registry_from_yaml(settings.data.source_config)
        report("M0 registry", True, f"{len(registry)} definitions")
    except Exception as exc:
        report("M0 registry", False, str(exc).splitlines()[0])

    report("Secrets directory", settings.database.password_file.is_file(), "")
    report("Frontend origin", True, settings.app_frontend_origin)
    report(
        "OpenTelemetry", None, "disabled" if not settings.observability.otel_enabled else "enabled"
    )

    import os

    configured_count = sum(1 for var in _M0_PROVIDER_CREDENTIAL_ENV_VARS if os.environ.get(var))
    total_count = len(_M0_PROVIDER_CREDENTIAL_ENV_VARS)
    report(
        "Provider credentials",
        None,
        f"{configured_count} of {total_count} configured (names only, never values)",
    )

    print("Trading Platform Doctor")
    print("-----------------------")
    print("\n".join(lines))
    print(f"{'Overall:':<22}{'PASS' if overall_ok else 'FAIL'}")
    return 0 if overall_ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="trading-platform")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("config-check", help="Validate Settings load correctly.").set_defaults(
        func=_cmd_config_check
    )
    subparsers.add_parser(
        "data-source-check", help="Validate the M0 provider registry parses."
    ).set_defaults(func=_cmd_data_source_check)
    subparsers.add_parser("db-check", help="Attempt a real PostgreSQL connection.").set_defaults(
        func=_cmd_db_check
    )

    create_owner_parser = subparsers.add_parser(
        "create-owner", help="Create the (or an additional recovery) owner account."
    )
    create_owner_parser.add_argument("--email", required=True)
    create_owner_parser.add_argument(
        "--recover",
        action="store_true",
        help=(
            "Explicit recovery mode (M1.8.3): allow another owner even if one exists, "
            "and if the email already exists, reset that account's password and revoke "
            "its sessions."
        ),
    )
    create_owner_parser.set_defaults(func=_cmd_create_owner)

    export_parser = subparsers.add_parser(
        "export-openapi", help="Write the current OpenAPI schema to a file."
    )
    export_parser.add_argument("output", help="Output path for the OpenAPI JSON file.")
    export_parser.set_defaults(func=_cmd_export_openapi)

    api_parser = subparsers.add_parser("api", help="Run the FastAPI app with uvicorn.")
    api_parser.add_argument("--host", default="127.0.0.1")
    api_parser.add_argument("--port", type=int, default=8000)
    api_parser.add_argument("--reload", action="store_true")
    api_parser.set_defaults(func=_cmd_api)

    subparsers.add_parser("worker", help="Run the background job worker (M1.15.5).").set_defaults(
        func=_cmd_worker
    )

    subparsers.add_parser(
        "doctor", help="Report environment/configuration/dependency health (M1.48)."
    ).set_defaults(func=_cmd_doctor)

    from trading_platform.instruments.cli import register as register_instrument_master

    register_instrument_master(subparsers)

    from trading_platform.marketdata.cli import register as register_market_data

    register_market_data(subparsers)

    from trading_platform.marketdata.cli import register_reference_data

    register_reference_data(subparsers)

    from trading_platform.fundamentals.cli import register as register_fundamentals

    register_fundamentals(subparsers)

    from trading_platform.news.cli import register as register_news

    register_news(subparsers)

    from trading_platform.assistant.cli import register as register_assistant

    register_assistant(subparsers)

    return parser


def _keep_output_printable() -> None:
    """A console or pipe whose encoding cannot show a character (a Windows pipe is usually cp1252,
    which has no arrow and no CJK) must not turn a finished command into a traceback: the character
    is shown as ``?`` instead. Found when ``news doctor`` was piped and died printing a line that
    had succeeded."""

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")


def main(argv: list[str] | None = None) -> int:
    _keep_output_printable()
    if sys.platform == "win32":
        # psycopg's async mode cannot run on the ProactorEventLoop
        # `asyncio.run()` uses by default on Windows — discovered by
        # actually running `db-check` here, not assumed. Every
        # subcommand that might touch the database (db-check, doctor,
        # create-owner) needs the selector policy in place before any
        # `asyncio.run`.
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
