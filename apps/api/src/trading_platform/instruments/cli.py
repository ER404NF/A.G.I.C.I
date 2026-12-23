"""``trading-platform instrument-master ...`` (M3.18).

Registered into the main parser by ``register``. Every subcommand talks to the local
database and local files only; ``import-file`` is the offline/manual path (a file saved by a
person or fetched elsewhere), so nothing here needs the network.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

SOURCE_CHOICES = (
    "iso_mic",
    "coinbase_public_products",
    "ecb_fx_reference_series",
    "treasury_auctions",
    "nasdaq_listed",
    "nasdaq_other_listed",
    "sec_company_tickers_exchange",
    "kap_bist_companies",
)
KAP_SOURCE = "kap_bist_companies"


def _print(payload: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True, default=str))
        return
    if isinstance(payload, dict):
        for key, value in payload.items():
            print(f"{key}: {value}")
    else:
        print(payload)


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


def _cmd_import_kap(args: argparse.Namespace) -> int:
    """``import-kap`` (saved page) and ``import-kap-csv`` (normalized CSV): the manual KAP
    snapshot path (M3.14). Same pipeline and gates as ``import-file``."""

    args.source = KAP_SOURCE
    return _cmd_import_file(args)


def _cmd_import_file(args: argparse.Namespace) -> int:
    from trading_platform.core.config import get_settings
    from trading_platform.instruments.master_service import refresh_from_snapshot
    from trading_platform.instruments.sources.base import RawSnapshot, SnapshotStore

    path = Path(args.file)
    if not path.is_file():
        print(f"FAIL: no such file: {path}")
        return 1
    settings = get_settings()
    now = datetime.now(UTC)
    snapshot = RawSnapshot(
        source_id=args.source,
        source_uri=path.resolve().as_uri(),
        content=path.read_bytes(),
        retrieved_at=now,
        filename=path.name,
    )
    store = SnapshotStore(settings.data.root)

    async def work(factory: async_sessionmaker[AsyncSession]) -> Any:
        return await refresh_from_snapshot(
            factory,
            store,
            args.source,
            snapshot,
            now=now,
            dry_run=args.dry_run,
            snapshot_only=args.snapshot_only,
        )

    result = _with_factory(work)
    _print(asdict(result), args.json)
    return 1 if result.outcome == "REJECTED" else 0


def _load_config() -> Any:
    from trading_platform.core.config import get_settings
    from trading_platform.instruments.config import load_instrument_master_config

    settings = get_settings()
    return settings, load_instrument_master_config(
        settings.data.source_config.parent / "instrument_master.yaml"
    )


def _user_agents() -> dict[str, str]:
    from trading_platform.core.config import sec_user_agent

    agents: dict[str, str] = {}
    for source_id in (
        "nasdaq_listed",
        "nasdaq_other_listed",
        "iso_mic",
        "coinbase_public_products",
        "ecb_fx_reference_series",
        "treasury_auctions",
    ):
        agents[source_id] = "TradingResearchPlatform/0.1 (local research; nasdaqtrader)"
    sec = sec_user_agent()
    if sec:
        agents["sec_company_tickers_exchange"] = sec
    return agents


def _cmd_refresh(args: argparse.Namespace) -> int:
    from trading_platform.data_sources.coinbase_gate import coinbase_allowed
    from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
    from trading_platform.instruments.master_service import DEFAULT_SOURCE_ORDER, refresh_sources
    from trading_platform.instruments.sources.base import SnapshotStore
    from trading_platform.marketdata.providers.policy import DeploymentMode

    settings, config = _load_config()
    source_ids = (
        [s for s in DEFAULT_SOURCE_ORDER if s != "coinbase_public_products" or coinbase_allowed()]
        if args.all
        else [args.source]
    )
    now = datetime.now(UTC)

    async def work(factory: async_sessionmaker[AsyncSession]) -> Any:
        async with HttpDirectoryFetcher(
            allowed_hosts=config.allowed_hosts(), user_agent="TradingResearchPlatform/0.1"
        ) as fetcher:
            return await refresh_sources(
                factory,
                SnapshotStore(settings.data.root),
                fetcher,
                config,
                source_ids,
                now=now,
                user_agents=_user_agents(),
                dry_run=args.dry_run,
                snapshot_only=args.snapshot_only,
                deployment_mode=DeploymentMode.LOCAL_PERSONAL.value,
            )

    outcomes = _with_factory(work)
    _print([asdict(o) for o in outcomes], True if args.json else False)
    return 0 if all(o.status in ("OK", "NOT_MODIFIED") for o in outcomes) else 1


def _alpaca_assets_source() -> Any:
    """The Alpaca assets client, or None without both keys (a seam for tests)."""

    from trading_platform.core.config import read_provider_credentials
    from trading_platform.marketdata.providers.alpaca_assets import AlpacaAssetsClient

    names = ("ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY")
    found = read_provider_credentials(names)
    if len(found) != len(names):
        return None
    return AlpacaAssetsClient(
        found["ALPACA_API_KEY_ID"].get_secret_value(),
        found["ALPACA_API_SECRET_KEY"].get_secret_value(),
    )


def _cmd_alpaca_assets(args: argparse.Namespace) -> int:
    """Fetch Alpaca's asset list and map it to instruments (ADR-0088). Asking Alpaca is read-only;
    without ``--execute`` nothing in the database changes and the plan is reported."""

    from trading_platform.instruments.alpaca_mapping import refresh_alpaca_mapping

    source = _alpaca_assets_source()
    if source is None:
        print(
            "error: Alpaca keys are not configured (ALPACA_API_KEY_ID, ALPACA_API_SECRET_KEY): "
            "see docs/evidence/OWNER-ACTIONS.md item 2"
        )
        return 2

    async def work(factory: async_sessionmaker[AsyncSession]) -> Any:
        try:
            async with factory() as session:
                report = await refresh_alpaca_mapping(
                    session, source, observed_at=datetime.now(UTC), execute=bool(args.execute)
                )
                if report.error is None and args.execute:
                    await session.commit()
        finally:
            close = getattr(source, "aclose", None)
            if close is not None:
                await close()
        return {**asdict(report), "executed": bool(args.execute) and report.error is None}

    report = _with_factory(work)
    _print(report, bool(args.json))
    return 1 if report["error"] else 0


def _cmd_source_check(args: argparse.Namespace) -> int:
    from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
    from trading_platform.instruments.master_service import check_source

    _, config = _load_config()

    async def _run() -> Any:
        async with HttpDirectoryFetcher(
            allowed_hosts=config.allowed_hosts(), user_agent="TradingResearchPlatform/0.1"
        ) as fetcher:
            return await check_source(
                fetcher,
                config,
                args.source,
                now=datetime.now(UTC),
                user_agent=_user_agents().get(args.source),
            )

    report = asyncio.run(_run())
    _print(report, args.json)
    return 0 if report["ok"] else 1


def _cmd_status(args: argparse.Namespace) -> int:
    from trading_platform.instruments.master_service import status
    from trading_platform.instruments.source_health import list_source_health

    _, config = _load_config()

    async def work(factory: async_sessionmaker[AsyncSession]) -> Any:
        async with factory() as session:
            payload = await status(session)
            payload["source_health"] = await list_source_health(
                session, config, now=datetime.now(UTC)
            )
            return payload

    _print(_with_factory(work), args.json)
    return 0


def _cmd_rebuild_search_index(args: argparse.Namespace) -> int:
    from trading_platform.instruments.master_service import rebuild_index

    async def work(factory: async_sessionmaker[AsyncSession]) -> Any:
        documents, build_id = await rebuild_index(factory, now=datetime.now(UTC))
        return {"search_documents": documents, "build_id": build_id}

    _print(_with_factory(work), args.json)
    return 0


def _cmd_candidates_list(args: argparse.Namespace) -> int:
    from trading_platform.instruments.candidates import list_candidates
    from trading_platform.instruments.enums import CandidateStatus

    async def work(factory: async_sessionmaker[AsyncSession]) -> Any:
        async with factory() as session:
            status = None if args.status == "ALL" else CandidateStatus(args.status)
            rows = await list_candidates(session, status)
            return [
                {
                    "candidate_id": str(c.candidate_id),
                    "type": c.candidate_type,
                    "status": c.status,
                    "score": str(c.score),
                    "old_instrument_id": str(c.old_instrument_id),
                    "evidence": c.evidence,
                }
                for c in rows
            ]

    _print(_with_factory(work), True if args.json else False)
    return 0


def _review(args: argparse.Namespace, *, approve: bool) -> int:
    from trading_platform.instruments import candidates
    from trading_platform.instruments.master_service import rebuild_index

    candidate_id = uuid.UUID(args.candidate_id)

    async def work(factory: async_sessionmaker[AsyncSession]) -> Any:
        now = datetime.now(UTC)
        async with factory() as session:
            try:
                if approve:
                    survivor = await candidates.approve(session, candidate_id, now=now)
                else:
                    await candidates.reject(session, candidate_id, now=now)
                    survivor = None
            except candidates.CandidateError as exc:
                await session.rollback()
                return {"ok": False, "error": str(exc)}
            await session.commit()
        if approve:
            await rebuild_index(factory, now=now)
        return {"ok": True, "survivor_instrument_id": str(survivor) if survivor else None}

    outcome = _with_factory(work)
    _print(outcome, args.json)
    return 0 if outcome["ok"] else 1


def _cmd_set_status(args: argparse.Namespace) -> int:
    """``set-status``: a person's lifecycle decision (DELISTED is never automatic)."""

    from trading_platform.instruments.enums import LifecycleStatus
    from trading_platform.instruments.lifecycle import LifecycleError, set_lifecycle
    from trading_platform.instruments.master_service import rebuild_index
    from trading_platform.instruments.resolution import ResolutionState, resolve_symbol

    if bool(args.instrument_id) == bool(args.symbol):
        _print({"ok": False, "error": "give exactly one of --instrument-id or --symbol"}, args.json)
        return 2
    status = LifecycleStatus(args.status)

    async def work(factory: async_sessionmaker[AsyncSession]) -> Any:
        now = datetime.now(UTC)
        async with factory() as session:
            if args.instrument_id:
                try:
                    instrument_id = uuid.UUID(args.instrument_id)
                except ValueError:
                    return {"ok": False, "error": "--instrument-id is not a UUID"}
            else:
                found = await resolve_symbol(session, args.symbol, market_mic=args.mic)
                if found.instrument_id is None or found.state not in (
                    ResolutionState.RESOLVED,
                    ResolutionState.INACTIVE,
                ):
                    return {
                        "ok": False,
                        "error": f"{args.symbol!r} did not resolve to one instrument "
                        f"({found.state.value}); pass --mic or --instrument-id",
                    }
                instrument_id = found.instrument_id
            try:
                previous = await set_lifecycle(
                    session, instrument_id, status, reason=args.reason, now=now
                )
            except LifecycleError as exc:
                await session.rollback()
                return {"ok": False, "error": str(exc)}
            await session.commit()
        changed = previous is not status
        if changed:
            await rebuild_index(factory, now=now)
        return {
            "ok": True,
            "instrument_id": str(instrument_id),
            "from": previous.value,
            "to": status.value,
            "changed": changed,
        }

    outcome = _with_factory(work)
    _print(outcome, args.json)
    return 0 if outcome["ok"] else 1


def _cmd_rebuild_from_snapshots(args: argparse.Namespace) -> int:
    from trading_platform.core.config import get_settings
    from trading_platform.instruments.rebuild import RebuildRefusedError, rebuild_from_snapshots

    settings = get_settings()

    async def work(factory: async_sessionmaker[AsyncSession]) -> Any:
        try:
            report = await rebuild_from_snapshots(
                factory,
                settings.data.root,
                source_ids=args.source or None,
                dry_run=args.dry_run,
            )
        except RebuildRefusedError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, **asdict(report)}

    outcome = _with_factory(work)
    _print(outcome, args.json)
    return 0 if outcome["ok"] else 1


def register(subparsers: Any) -> None:
    master = subparsers.add_parser("instrument-master", help="Instrument master (M3.18).")
    master.add_argument("--json", action="store_true", help="Machine-readable output.")
    commands = master.add_subparsers(dest="master_command", required=True)

    imp = commands.add_parser("import-file", help="Import a saved directory file offline.")
    imp.add_argument("--source", required=True, choices=SOURCE_CHOICES)
    imp.add_argument("--file", required=True)
    imp.add_argument("--dry-run", action="store_true", help="Plan only; do not apply.")
    imp.add_argument("--snapshot-only", action="store_true", help="Store + stage, no reconcile.")
    imp.set_defaults(func=_cmd_import_file)

    refresh = commands.add_parser("refresh", help="Fetch and process configured sources.")
    target = refresh.add_mutually_exclusive_group(required=True)
    target.add_argument("--all", action="store_true")
    # `nasdaq_mfunds` is refresh-only: it has no parser, and the refusal outside the local personal
    # deployment mode (M3 test 027) has to be reachable from the command line.
    target.add_argument("--source", choices=(*SOURCE_CHOICES, "nasdaq_mfunds"))
    refresh.add_argument("--dry-run", action="store_true", help="Plan only; do not apply.")
    refresh.add_argument(
        "--snapshot-only", action="store_true", help="Store + stage, no reconcile."
    )
    refresh.set_defaults(func=_cmd_refresh)

    assets = commands.add_parser(
        "alpaca-assets",
        help="Map Alpaca's U.S. equity assets to instruments (--execute: contacts Alpaca, writes).",
    )
    assets.add_argument(
        "--execute",
        action="store_true",
        help="Write the mapping; without it the plan is reported (Alpaca is still asked).",
    )
    assets.set_defaults(func=_cmd_alpaca_assets)

    check = commands.add_parser("source-check", help="Fetch + validate a source; stores nothing.")
    check.add_argument("source", choices=SOURCE_CHOICES)
    check.set_defaults(func=_cmd_source_check)

    for name, help_text in (
        ("import-kap", "Import a saved KAP BIST-companies HTML page (manual snapshot)."),
        (
            "import-kap-csv",
            "Import a normalized KAP CSV: code,company_name,province,audit_company.",
        ),
    ):
        kap = commands.add_parser(name, help=help_text)
        kap.add_argument("--file", required=True)
        kap.add_argument("--dry-run", action="store_true", help="Plan only; do not apply.")
        kap.add_argument(
            "--snapshot-only", action="store_true", help="Store + stage, no reconcile."
        )
        kap.set_defaults(func=_cmd_import_kap)

    commands.add_parser("status", help="Sources, counts, candidates, build id.").set_defaults(
        func=_cmd_status
    )
    commands.add_parser(
        "rebuild-search-index", help="Rebuild the search projection from canonical tables."
    ).set_defaults(func=_cmd_rebuild_search_index)

    rebuild = commands.add_parser(
        "rebuild-from-snapshots",
        help="Replay stored raw snapshots into an EMPTY database (refuses otherwise).",
    )
    rebuild.add_argument("--source", action="append", choices=SOURCE_CHOICES)
    rebuild.add_argument("--dry-run", action="store_true", help="List what would be replayed.")
    rebuild.set_defaults(func=_cmd_rebuild_from_snapshots)

    set_status = commands.add_parser(
        "set-status", help="Record a person's lifecycle decision (e.g. DELISTED) with a reason."
    )
    set_status.add_argument("--instrument-id")
    set_status.add_argument("--symbol")
    set_status.add_argument("--mic", help="Disambiguates --symbol across markets.")
    set_status.add_argument(
        "--status", required=True, choices=["ACTIVE", "INACTIVE", "SUSPENDED", "DELISTED"]
    )
    set_status.add_argument("--reason", required=True)
    set_status.set_defaults(func=_cmd_set_status)

    cand = commands.add_parser("candidates", help="Reconciliation candidates.")
    cand_commands = cand.add_subparsers(dest="candidates_command", required=True)
    listing = cand_commands.add_parser("list")
    listing.add_argument(
        "--status", default="PENDING", choices=["PENDING", "ACCEPTED", "REJECTED", "ALL"]
    )
    listing.set_defaults(func=_cmd_candidates_list)
    approve = cand_commands.add_parser("approve")
    approve.add_argument("candidate_id")
    approve.set_defaults(func=lambda a: _review(a, approve=True))
    reject = cand_commands.add_parser("reject")
    reject.add_argument("candidate_id")
    reject.set_defaults(func=lambda a: _review(a, approve=False))
