"""``trading-platform market-data ...`` (M4.65, M4.122).

Local files and the local database only, with one deliberate exception: ``stream-test``
(M4.124) connects to a REAL live provider feed for a bounded time to report what arrived. Every
other command here contacts nothing.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


def _with_factory[T](work: Callable[[async_sessionmaker[AsyncSession], Path], Awaitable[T]]) -> T:
    from trading_platform.core.config import get_settings
    from trading_platform.db.engine import create_database_engine
    from trading_platform.db.session import create_session_factory
    from trading_platform.marketdata.parquet_store import BARS_SUBPATH

    settings = get_settings()

    async def _run() -> T:
        engine = create_database_engine(settings)
        try:
            return await work(
                create_session_factory(engine), settings.data.root.joinpath(*BARS_SUBPATH)
            )
        finally:
            await engine.dispose()

    return asyncio.run(_run())


def _cmd_fsck(args: argparse.Namespace) -> int:
    from trading_platform.marketdata.ingest import run_fsck
    from trading_platform.marketdata.parquet_store import HistoricalBarStore

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        store = HistoricalBarStore(root)
        removed = store.clean_temp() if args.clean_temp else 0
        issues = await run_fsck(factory, store)
        return {
            "root": str(root),
            "ok": not issues,
            "temp_files_removed": removed,
            "issues": [asdict(issue) for issue in issues],
        }

    report = _with_factory(work)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"market-data store: {report['root']}")
        for issue in report["issues"]:
            detail = f" ({issue['detail']})" if issue["detail"] else ""
            print(f"  {issue['kind']}: {issue['path']}{detail}")
        print(
            "OK: files and manifest agree" if report["ok"] else f"{len(report['issues'])} issue(s)"
        )
    return 0 if report["ok"] else 1


def _cmd_compact(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime

    from trading_platform.marketdata.ingest import compact_registered_partition
    from trading_platform.marketdata.parquet_store import HistoricalBarStore

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        store = HistoricalBarStore(root)
        targets = [args.partition] if args.partition else store.partitions_with_fragments()
        done = []
        for directory in targets:
            outcome = await compact_registered_partition(
                factory, store, directory, now=datetime.now(UTC)
            )
            if outcome is not None:
                done.append(asdict(outcome))
        return {"root": str(root), "compacted": done}

    report = _with_factory(work)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        for item in report["compacted"]:
            print(f"compacted {item['partition']}: removed {item['removed']} fragment(s)")
        if not report["compacted"]:
            print("nothing to compact")
    return 0


def register(subparsers: Any) -> None:
    market = subparsers.add_parser("market-data", help="Market-data store maintenance (M4).")
    market.add_argument("--json", action="store_true", help="Machine-readable output.")
    commands = market.add_subparsers(dest="market_command", required=True)
    fsck = commands.add_parser(
        "fsck", help="Compare the Parquet tree with the active file manifest."
    )
    fsck.add_argument(
        "--clean-temp", action="store_true", help="Delete abandoned temp files from crashed writes."
    )
    fsck.set_defaults(func=_cmd_fsck)
    compact = commands.add_parser(
        "compact", help="Merge small Parquet fragments (register first, delete after)."
    )
    compact.add_argument("--partition", help="One partition path; default: every fragmented one.")
    compact.set_defaults(func=_cmd_compact)
    coverage = commands.add_parser("coverage", help="Stored coverage and gaps of one instrument.")
    coverage.add_argument("--instrument", required=True, help="Instrument UUID.")
    coverage.set_defaults(func=_cmd_coverage)
    gaps = commands.add_parser("gaps", help="List recorded gaps.")
    gaps.add_argument("--instrument", help="Instrument UUID.")
    gaps.add_argument("--status", help="OPEN, WAITING_PROVIDER_WINDOW, RESOLVED, ...")
    gaps.add_argument("--limit", type=int, default=100)
    gaps.set_defaults(func=_cmd_gaps)
    backfill = commands.add_parser(
        "backfill", help="Plan a backfill (--dry-run) or fetch the missing bars (--execute)."
    )
    backfill.add_argument("--instrument", required=True, help="Instrument UUID.")
    backfill.add_argument("--timeframe", type=int, required=True, help="Bar size in seconds.")
    backfill.add_argument("--start", required=True, help="ISO 8601 start (UTC if no offset).")
    backfill.add_argument("--end", required=True, help="ISO 8601 end, exclusive.")
    backfill.add_argument("--dry-run", action="store_true", help="Report only; no mutation.")
    backfill.add_argument(
        "--execute",
        action="store_true",
        help="Fetch the missing bars from the resolved provider (contacts it) and store them.",
    )
    backfill.set_defaults(func=_cmd_backfill)
    calendar = commands.add_parser(
        "calendar-refresh",
        help="Fetch Alpaca's U.S. market calendar into the session table (--execute: contacts it).",
    )
    calendar.add_argument("--start", required=True, help="First date, YYYY-MM-DD (inclusive).")
    calendar.add_argument("--end", required=True, help="Last date, YYYY-MM-DD (inclusive).")
    calendar.add_argument(
        "--execute",
        action="store_true",
        help="Contact Alpaca and store the sessions; without it nothing is contacted or changed.",
    )
    calendar.set_defaults(func=_cmd_calendar_refresh)
    actions = commands.add_parser(
        "corporate-actions-refresh",
        help="Fetch Alpaca corporate actions for symbols (--execute: contacts Alpaca).",
    )
    actions.add_argument("--symbols", required=True, help="Comma-separated U.S. symbols.")
    actions.add_argument("--start", required=True, help="First process date, YYYY-MM-DD.")
    actions.add_argument("--end", required=True, help="Last process date, YYYY-MM-DD (inclusive).")
    actions.add_argument(
        "--execute",
        action="store_true",
        help="Contact Alpaca and store the actions; without it nothing is contacted or changed.",
    )
    actions.set_defaults(func=_cmd_corporate_actions_refresh)
    adjusted = commands.add_parser(
        "adjusted-series",
        help="Derive split-adjusted bars from RAW bars and stored actions (--execute: writes).",
    )
    adjusted.add_argument("--instrument", required=True, help="Instrument UUID.")
    adjusted.add_argument("--timeframe", type=int, required=True, help="Bar size in seconds.")
    adjusted.add_argument("--start", required=True, help="ISO 8601 start (UTC if no offset).")
    adjusted.add_argument("--end", required=True, help="ISO 8601 end, exclusive.")
    adjusted.add_argument(
        "--known-at", help="ISO 8601: apply only actions this system had seen by then."
    )
    adjusted.add_argument(
        "--execute", action="store_true", help="Store the derived series; otherwise report only."
    )
    adjusted.set_defaults(func=_cmd_adjusted_series)
    imported = commands.add_parser(
        "import-bist-csv",
        help="Store a hand-saved Borsa Istanbul daily file (ohlcv_v1 + manifest) as bars.",
    )
    imported.add_argument("--file", required=True, help="The data CSV (in data/imports/inbox).")
    imported.add_argument("--manifest", required=True, help="Its manifest, YAML or JSON.")
    imported.add_argument("--instrument", required=True, help="Instrument UUID (on XIST).")
    imported.add_argument(
        "--official",
        action="store_true",
        help="Declare the file is Borsa Istanbul's own data (label OFFICIAL_DELAYED_MANUAL).",
    )
    imported.add_argument(
        "--execute",
        action="store_true",
        help="Store the bars and move the pair; without it every check runs and nothing changes.",
    )
    imported.set_defaults(func=_cmd_import_bist_csv)
    raw = commands.add_parser(
        "raw-artifacts",
        help="Raw provider answers kept on disk: size against the cap, and pruning.",
    )
    raw.add_argument(
        "--prune",
        action="store_true",
        help="Plan the removal of the oldest VERIFIED artifacts while the tree is over its cap.",
    )
    raw.add_argument(
        "--execute", action="store_true", help="With --prune: delete what the plan names."
    )
    raw.set_defaults(func=_cmd_raw_artifacts)
    repair = commands.add_parser(
        "repair-gaps",
        help="Repair live gaps through REST (--execute: contacts the provider).",
    )
    repair.add_argument(
        "--gap", help="One gap UUID: tried now even if its backoff or attempt limit says wait."
    )
    repair.add_argument("--limit", type=int, default=10, help="Most gaps repaired in one run.")
    repair.add_argument(
        "--execute",
        action="store_true",
        help="Fetch and reconcile; without it the gaps are listed and nothing is contacted.",
    )
    repair.set_defaults(func=_cmd_repair_gaps)
    doctor = commands.add_parser("doctor", help="Local health checks (contacts no provider).")
    doctor.set_defaults(func=_cmd_doctor)
    stream_test = commands.add_parser(
        "stream-test", help="Connect to a live provider feed briefly and report what arrived."
    )
    stream_test.add_argument("--provider", required=True, help="e.g. coinbase_exchange.")
    stream_test.add_argument("--instrument", required=True, help="Instrument UUID.")
    stream_test.add_argument("--seconds", type=int, default=30, help="How long to listen.")
    stream_test.set_defaults(func=_cmd_stream_test)


def register_reference_data(subparsers: Any) -> None:
    """``trading-platform reference-data ...`` (M4.30, M4.31, M4.122) — a TOP-LEVEL command, not
    nested under ``market-data``, matching the spec's own CLI list exactly."""

    reference = subparsers.add_parser(
        "reference-data", help="ECB/Treasury reference observations (M4.30, M4.31)."
    )
    reference.add_argument("--json", action="store_true", help="Machine-readable output.")
    commands = reference.add_subparsers(dest="reference_command", required=True)
    refresh = commands.add_parser(
        "refresh", help="Fetch the real ECB/Treasury sources and store new/changed observations."
    )
    target = refresh.add_mutually_exclusive_group(required=True)
    target.add_argument("--all", action="store_true")
    target.add_argument("--source", choices=("ecb", "us_treasury"))
    refresh.add_argument(
        "--days",
        type=int,
        default=None,
        help="ECB lookback window in days (default: reference_fetch.DEFAULT_ECB_LOOKBACK_DAYS).",
    )
    refresh.add_argument("--year", type=int, default=None, help="Treasury year (default: now).")
    refresh.set_defaults(func=_cmd_reference_refresh)


# -- read-only reports (M4.122-M4.123): coverage, gaps, backfill --dry-run, doctor ---------------
ALPACA_CREDENTIALS = ("ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY")


def _parse_instant(text: str) -> int:
    from datetime import UTC, datetime

    from trading_platform.marketdata.models import NS_PER_SECOND

    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)  # a bare timestamp is UTC, never local time
    return int(moment.timestamp()) * NS_PER_SECOND


def _service(session: AsyncSession, root: Path) -> Any:
    from trading_platform.marketdata.service_wiring import make_query_service

    return make_query_service(session, root)


def _emit(report: dict[str, Any], as_json: bool, lines: list[str]) -> None:
    if as_json:
        print(json.dumps(report, indent=2, sort_keys=True, default=str))
    else:
        print("\n".join(lines))


def _cmd_coverage(args: argparse.Namespace) -> int:
    import uuid

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        from trading_platform.marketdata.query_service import InstrumentNotFoundError

        try:
            async with factory() as session:
                report = await _service(session, root).get_coverage(uuid.UUID(args.instrument))
        except InstrumentNotFoundError:
            return {"error": "instrument not found"}
        return {
            "instrument_id": args.instrument,
            "series": [
                {k: (str(v) if k.endswith("_ns") else v) for k, v in row.items()}
                for row in report.series
            ],
            "open_gaps": [
                {
                    "start_ns": str(g.start_ns),
                    "end_ns": str(g.end_ns),
                    "reason": g.reason,
                    "status": g.status,
                }
                for g in report.open_gaps
            ],
        }

    report = _with_factory(work)
    if "error" in report:
        print(f"error: {report['error']}")
        return 2
    lines = [f"coverage for {args.instrument}"]
    lines += [
        f"  {r['provider_id']}/{r['feed_id']} {r['timeframe_seconds']}s "
        f"[{r['start_ns']}, {r['end_ns']}) {r['quality']}"
        for r in report["series"]
    ] or ["  no stored coverage"]
    lines += [
        f"  gap {g['status']} {g['reason']} [{g['start_ns']}, {g['end_ns']})"
        for g in report["open_gaps"]
    ]
    _emit(report, args.json, lines)
    return 0


def _cmd_gaps(args: argparse.Namespace) -> int:
    import uuid

    from sqlalchemy import select

    from trading_platform.marketdata.db_models import MarketDataGap

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        async with factory() as session:
            statement = select(MarketDataGap).order_by(MarketDataGap.start_ns)
            if args.instrument:
                statement = statement.where(
                    MarketDataGap.instrument_id == uuid.UUID(args.instrument)
                )
            if args.status:
                statement = statement.where(MarketDataGap.status == args.status.upper())
            rows = (await session.execute(statement.limit(args.limit))).scalars().all()
        return {
            "gaps": [
                {
                    "instrument_id": str(g.instrument_id),
                    "provider_id": g.provider_id,
                    "feed_id": g.feed_id,
                    "timeframe_seconds": g.timeframe_seconds,
                    "start_ns": str(g.start_ns),
                    "end_ns": str(g.end_ns),
                    "reason": g.reason,
                    "status": g.status,
                }
                for g in rows
            ]
        }

    report = _with_factory(work)
    lines = [
        f"{g['status']:<24} {g['reason']:<16} {g['provider_id']}/{g['feed_id']} "
        f"{g['instrument_id']} [{g['start_ns']}, {g['end_ns']})"
        for g in report["gaps"]
    ] or ["no gaps"]
    _emit(report, args.json, lines)
    return 0


def _cmd_backfill(args: argparse.Namespace) -> int:
    """Plan a backfill and report (``--dry-run``: nothing is mutated or contacted), or run it
    (``--execute``: the provider the resolver picks is contacted and the bars are stored). A
    provider without an adapter in this build is refused, never guessed at."""

    import uuid
    from datetime import UTC, datetime

    from trading_platform.marketdata.chunking import plan_chunks
    from trading_platform.marketdata.models import NS_PER_SECOND
    from trading_platform.marketdata.providers import registry
    from trading_platform.marketdata.providers.limits import SOURCE_LIMITS

    execute = bool(getattr(args, "execute", False))
    if execute and args.dry_run:
        print("error: choose --dry-run or --execute, not both")
        return 2
    if not args.dry_run and not execute:
        print("error: choose --dry-run (report only) or --execute; only --dry-run contacts nothing")
        return 2
    start_ns, end_ns = _parse_instant(args.start), _parse_instant(args.end)
    if not start_ns < end_ns:
        print("error: --start must be before --end")
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        from trading_platform.instruments.models import Instrument

        instrument_id = uuid.UUID(args.instrument)
        if execute:
            return await _execute_backfill(factory, root, instrument_id, args, start_ns, end_ns)
        async with factory() as session:
            instrument = await session.get(Instrument, instrument_id)
            if instrument is None:
                return {"error": "instrument not found"}
            service = _service(session, root)
            plan = await service.plan_backfill(
                instrument_id,
                timeframe_seconds=args.timeframe,
                start_ns=start_ns,
                end_ns=end_ns,
                now_ns=int(datetime.now(UTC).timestamp()) * NS_PER_SECOND,
            )
            coverage = await service.get_coverage(instrument_id)
        source = plan.source
        limits = SOURCE_LIMITS.get(source.provider_id) if source else None
        per_request = (limits.max_candles_per_request if limits else None) or 10_000
        requests = sum(len(plan_chunks(s, e, args.timeframe, per_request)) for s, e in plan.missing)
        rows = sum((e - s) // (args.timeframe * NS_PER_SECOND) for s, e in plan.missing)
        warnings = list(plan.notes)
        reason = registry.unavailable_reason(source.provider_id) if source else None
        if reason:
            warnings.append(reason)
        if plan.unavailable_reason:
            warnings.append(plan.unavailable_reason)
        return {
            "instrument": {"id": args.instrument, "symbol": instrument.display_symbol},
            "source": (
                {
                    "provider_id": source.provider_id,
                    "feed_id": source.feed_id,
                    "quality": source.quality.value,
                }
                if source
                else None
            ),
            "requested": {"start_ns": str(start_ns), "end_ns": str(end_ns)},
            "existing_coverage": [
                [str(r["start_ns"]), str(r["end_ns"])]
                for r in coverage.series
                if source
                and r["provider_id"] == source.provider_id
                and r["timeframe_seconds"] == args.timeframe
            ],
            "missing": [[str(s), str(e)] for s, e in plan.missing],
            "estimated_provider_requests": requests,
            "provider_limits": asdict(limits) if limits else None,
            "warnings": warnings,
            "rough_rows_upper_bound": rows,
            "rough_storage_bytes": rows * 40,  # order of magnitude only (compressed Parquet)
            "mutated": False,
        }

    report = _with_factory(work)
    if "error" in report:
        print(f"error: {report['error']}")
        return 2
    if execute:
        _emit(report, args.json, [f"{key:<16}{value}" for key, value in report.items()])
        return 0
    lines = [
        f"instrument      {report['instrument']['symbol']} ({report['instrument']['id']})",
        f"source          {report['source']}",
        f"requested       [{start_ns}, {end_ns})",
        f"missing         {report['missing'] or 'nothing'}",
        f"provider calls  ~{report['estimated_provider_requests']}",
        f"rows (upper)    ~{report['rough_rows_upper_bound']}",
        *[f"warning         {w}" for w in report["warnings"]],
        "dry run: nothing was changed",
    ]
    _emit(report, args.json, lines)
    return 0


async def _execute_backfill(
    factory: async_sessionmaker[AsyncSession],
    root: Path,
    instrument_id: Any,
    args: argparse.Namespace,
    start_ns: int,
    end_ns: int,
) -> dict[str, Any]:
    from datetime import UTC, datetime

    from trading_platform.core.config import get_settings
    from trading_platform.marketdata.backfill import BackfillRequest
    from trading_platform.marketdata.backfill_job import (
        execute_backfill_job,
        load_session_classifier,
    )
    from trading_platform.marketdata.disk import backfill_pause_reason
    from trading_platform.marketdata.models import NS_PER_SECOND
    from trading_platform.marketdata.parquet_store import HistoricalBarStore
    from trading_platform.marketdata.providers import registry
    from trading_platform.marketdata.raw_artifacts import RAW_SUBPATH, make_raw_sink
    from trading_platform.marketdata.shared_ratelimit import shared_budget_for

    max_local_gb = get_settings().market_data_max_local_gb
    raw_root = get_settings().data.root.joinpath(*RAW_SUBPATH)
    async with factory() as session:
        plan = await _service(session, root).plan_backfill(
            instrument_id,
            timeframe_seconds=args.timeframe,
            start_ns=start_ns,
            end_ns=end_ns,
            now_ns=int(datetime.now(UTC).timestamp()) * NS_PER_SECOND,
        )
    source = plan.source
    if source is None:
        return {"error": plan.unavailable_reason or "no market-data source is available"}
    request = BackfillRequest(
        instrument_id=instrument_id,
        provider_id=source.provider_id,
        feed_id=source.feed_id,
        timeframe_seconds=args.timeframe,
        start_ns=start_ns,
        end_ns=end_ns,
    )
    provider = registry.build_adapter(
        source.provider_id,
        session_classifier=await load_session_classifier(factory, request),
    )
    if provider is None:
        return {
            "error": registry.unavailable_reason(source.provider_id)
            or f"no adapter for {source.provider_id} exists in this build"
        }
    try:
        # the budget every process shares for this provider: 90% of its documented limit (ADR-0083)
        result = await execute_backfill_job(
            request.payload(),
            factory=factory,
            store=HistoricalBarStore(root),
            provider=provider,
            now=datetime.now(UTC),
            budget=shared_budget_for(source.provider_id, factory),
            disk_guard=lambda: backfill_pause_reason(root, max_local_gb),
            raw_sink=make_raw_sink(factory, raw_root, now=datetime.now(UTC)),
        )
    finally:
        close = getattr(provider, "aclose", None)
        if close is not None:
            await close()
    return {"executed": True, "provider_id": source.provider_id, **result}


async def _calendar_check(factory: async_sessionmaker[AsyncSession]) -> str:
    """Informational, never FAILED for an empty table: without stored sessions intraday Alpaca bars
    are stored UNKNOWN, which is the truth and not a fault of the store."""

    from trading_platform.marketdata import repository as repo
    from trading_platform.marketdata.calendar import US_EQUITY_GROUP

    try:
        async with factory() as session:
            rows, first, last = await repo.calendar_summary(session, US_EQUITY_GROUP)
    except Exception as exc:  # noqa: BLE001 - reported, not raised
        return f"FAILED: {type(exc).__name__}"
    if rows == 0:
        return "none stored: Alpaca intraday bars are stored UNKNOWN until `calendar-refresh` runs"
    return f"{rows} session rows, {first} .. {last}"


def _probe_writable(root: Path) -> str:
    import uuid

    try:
        root.mkdir(parents=True, exist_ok=True)
        probe = root / f".doctor-{uuid.uuid4().hex}"
        probe.write_text("ok")
        probe.unlink()
    except OSError as exc:
        return f"FAILED: {type(exc).__name__}"
    return "ok"


def _disk_cap_check(root: Path, max_local_gb: int) -> str:
    """M4.145: ``ok`` below 85% of the cap, ``WARNING`` from 85%, ``FAILED`` at the cap (where a
    backfill would already refuse to continue). A warning alone does not fail ``doctor``."""

    from trading_platform.marketdata.disk import DiskLevel, disk_report

    report = disk_report(root, max_local_gb)
    if report.level is DiskLevel.OK:
        return "ok"
    prefix = "WARNING" if report.level is DiskLevel.WARNING else "FAILED"
    return f"{prefix}: {report.describe()}"


def _calendar_source() -> Any:
    """The Alpaca calendar client, or None when the keys are not configured (a seam for tests)."""

    from trading_platform.core.config import read_provider_credentials
    from trading_platform.marketdata.providers.alpaca_calendar import AlpacaCalendarClient

    found = read_provider_credentials(ALPACA_CREDENTIALS)
    if len(found) != len(ALPACA_CREDENTIALS):
        return None
    return AlpacaCalendarClient(
        found["ALPACA_API_KEY_ID"].get_secret_value(),
        found["ALPACA_API_SECRET_KEY"].get_secret_value(),
    )


def _cmd_calendar_refresh(args: argparse.Namespace) -> int:
    """Without ``--execute``: report what is stored for the range and what would be asked of
    Alpaca (nothing is contacted or changed). With it: fetch, parse, store, commit."""

    from datetime import UTC, date, datetime

    from trading_platform.marketdata import repository as repo
    from trading_platform.marketdata.calendar import US_EQUITY_GROUP
    from trading_platform.marketdata.calendar_fetch import refresh_us_equity_calendar
    from trading_platform.marketdata.providers import registry

    try:
        start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    except ValueError:
        print("error: --start and --end are dates, YYYY-MM-DD")
        return 2
    if start > end:
        print("error: --start is after --end")
        return 2
    reason = registry.unavailable_reason("alpaca") if args.execute else None
    if reason is not None:
        print(f"error: {reason}")
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        async with factory() as session:
            stored, first, last = await repo.calendar_summary(session, US_EQUITY_GROUP, start, end)
            if not args.execute:
                return {
                    "range": [str(start), str(end)],
                    "stored_rows_in_range": stored,
                    "stored_first": str(first) if first else None,
                    "stored_last": str(last) if last else None,
                    "would_request": f"GET /v2/calendar start={start} end={end} (inclusive)",
                    "mutated": False,
                }
            source = _calendar_source()
            try:
                report = await refresh_us_equity_calendar(
                    session, source, start, end, observed_at=datetime.now(UTC)
                )
                await session.commit()  # a report with an error changed nothing: a no-op commit
            finally:
                close = getattr(source, "aclose", None)
                if close is not None:
                    await close()
        return {**asdict(report), "mutated": report.error is None}

    report = _with_factory(work)
    if not args.execute:
        lines = [
            f"range           {report['range'][0]} .. {report['range'][1]}",
            f"stored rows     {report['stored_rows_in_range']}",
            f"would request   {report['would_request']}",
            "dry run: nothing was contacted or changed (add --execute)",
        ]
    else:
        lines = [
            f"range           {report['requested_from']} .. {report['requested_to']}",
            f"days returned   {report['days_returned']}",
            f"rows stored     {report['rows_stored']}",
            f"rows removed    {report['rows_removed']}",
            f"unparsable      {report['unparsable']}",
            f"outside range   {report['outside_range']}",
            *[f"warning         {w}" for w in report["warnings"]],
        ]
        if report["error"]:
            lines.append(f"error           {report['error']}")
    _emit(report, args.json, lines)
    return 1 if report.get("error") else 0  # the dry-run report has no error key


def _corporate_action_source() -> Any:
    """The Alpaca corporate-actions client, or None without keys (a seam for tests)."""

    from trading_platform.core.config import read_provider_credentials
    from trading_platform.marketdata.providers.alpaca_corporate_actions import (
        AlpacaCorporateActionsClient,
    )

    found = read_provider_credentials(ALPACA_CREDENTIALS)
    if len(found) != len(ALPACA_CREDENTIALS):
        return None
    return AlpacaCorporateActionsClient(
        found["ALPACA_API_KEY_ID"].get_secret_value(),
        found["ALPACA_API_SECRET_KEY"].get_secret_value(),
    )


def _cmd_corporate_actions_refresh(args: argparse.Namespace) -> int:
    """Without ``--execute``: report what is stored and what would be asked (nothing is contacted
    or changed). With it: fetch every page, parse, store, commit (ADR-0085)."""

    from datetime import UTC, date, datetime

    from sqlalchemy import func, select

    from trading_platform.marketdata.corporate_action_fetch import refresh_corporate_actions
    from trading_platform.marketdata.db_models import CorporateActionRow
    from trading_platform.marketdata.providers import registry

    try:
        start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    except ValueError:
        print("error: --start and --end are dates, YYYY-MM-DD")
        return 2
    if start > end:
        print("error: --start is after --end")
        return 2
    symbols = sorted({s.strip().upper() for s in args.symbols.split(",") if s.strip()})
    if not symbols:
        print("error: --symbols names no symbol")
        return 2
    reason = registry.unavailable_reason("alpaca") if args.execute else None
    if reason is not None:
        print(f"error: {reason}")
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        async with factory() as session:
            if not args.execute:
                stored = (
                    await session.execute(
                        select(func.count())
                        .select_from(CorporateActionRow)
                        .where(
                            CorporateActionRow.symbol.in_(symbols),
                            CorporateActionRow.process_date.between(start, end),
                        )
                    )
                ).scalar_one()
                return {
                    "symbols": symbols,
                    "range": [str(start), str(end)],
                    "stored_actions_in_range": stored,
                    "would_request": "GET /v1/corporate-actions (process_date, inclusive)",
                    "mutated": False,
                }
            source = _corporate_action_source()
            try:
                report = await refresh_corporate_actions(
                    session, source, symbols, start, end, observed_at=datetime.now(UTC)
                )
                # nothing is added before every page was read, so a failed run commits nothing
                await session.commit()
            finally:
                close = getattr(source, "aclose", None)
                if close is not None:
                    await close()
        return {**asdict(report), "mutated": report.error is None}

    report = _with_factory(work)
    if not args.execute:
        lines = [
            f"symbols         {', '.join(report['symbols'])}",
            f"range           {report['range'][0]} .. {report['range'][1]}",
            f"stored actions  {report['stored_actions_in_range']}",
            f"would request   {report['would_request']}",
            "dry run: nothing was contacted or changed (add --execute)",
        ]
    else:
        lines = [
            f"pages           {report['pages']}",
            f"returned        {report['actions_returned']}",
            f"inserted        {report['inserted']}",
            f"revised         {report['revised']}",
            f"unchanged       {report['unchanged']}",
            f"unmapped        {report['unmapped']}",
            *[f"warning         {w}" for w in report["warnings"]],
        ]
        if report["error"]:
            lines.append(f"error           {report['error']}")
    _emit(report, args.json, lines)
    return 1 if report.get("error") else 0


def _cmd_adjusted_series(args: argparse.Namespace) -> int:
    """Derive the split-adjusted series (``DERIVED_CUSTOM``) from stored RAW bars and actions.
    Reads only unless ``--execute``; RAW is never written (ADR-0085)."""

    import uuid
    from datetime import UTC, datetime

    from trading_platform.marketdata import repository as repo
    from trading_platform.marketdata.adjusted_series import (
        build_split_adjusted_series,
        split_events,
    )

    try:
        instrument_id = uuid.UUID(args.instrument)
        start_ns, end_ns = _parse_instant(args.start), _parse_instant(args.end)
        known_at = (
            datetime.fromtimestamp(_parse_instant(args.known_at) / 10**9, UTC)
            if args.known_at
            else None
        )
    except ValueError:
        print("error: --instrument is a UUID; --start, --end and --known-at are ISO 8601")
        return 2
    if not start_ns < end_ns:
        print("error: --start must be before --end")
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        from trading_platform.marketdata.parquet_store import HistoricalBarStore

        store = HistoricalBarStore(root)
        async with factory() as session:
            plan = await _service(session, root).plan_backfill(
                instrument_id,
                timeframe_seconds=args.timeframe,
                start_ns=start_ns,
                end_ns=end_ns,
                now_ns=int(datetime.now(UTC).timestamp()) * 10**9,
            )
            known = await repo.corporate_actions_for(session, instrument_id, known_at=known_at)
        if plan.source is None:
            return {"error": plan.unavailable_reason or "no market-data source is available"}
        if not args.execute:
            events, skipped = split_events(known)
            return {
                "source": f"{plan.source.provider_id}/{plan.source.feed_id}",
                "splits_known": [
                    {
                        "action_id": e.action_id,
                        "effective_date": str(e.effective_date),
                        "ratio": str(e.ratio.normalize()),
                    }
                    for e in events
                ],
                "skipped": skipped,
                "mutated": False,
            }
        built = await build_split_adjusted_series(
            factory,
            store,
            instrument_id=instrument_id,
            provider_id=plan.source.provider_id,
            feed_id=plan.source.feed_id,
            timeframe_seconds=args.timeframe,
            start_ns=start_ns,
            end_ns=end_ns,
            now=datetime.now(UTC),
            known_at=known_at,
        )
        return {**asdict(built), "mutated": built.written > 0}

    report = _with_factory(work)
    if "error" in report:
        print(f"error: {report['error']}")
        return 2
    if not args.execute:
        lines = [
            f"source          {report['source']}",
            f"splits known    {len(report['splits_known'])}",
            *[
                f"  {s['effective_date']}  x{s['ratio']}  {s['action_id']}"
                for s in report["splits_known"]
            ],
            *[f"skipped         {s}" for s in report["skipped"]],
            "dry run: nothing was written (add --execute)",
        ]
    else:
        lines = [
            f"raw bars        {report['raw_bars']}",
            f"adjusted bars   {report['adjusted_bars']}",
            f"written         {report['written']} (new {report['new']}, "
            f"revised {report['revised']}, unchanged {report['unchanged']})",
            *[f"note            {n}" for n in report["notes"]],
        ]
    _emit(report, args.json, lines)
    return 0


def _cmd_import_bist_csv(args: argparse.Namespace) -> int:
    """Check (and with ``--execute`` store) a manually saved Borsa Istanbul daily file. A file that
    fails any check is refused whole; with ``--execute`` the pair then moves to
    ``data/imports/rejected`` with the reasons (ADR-0087)."""

    import uuid
    from datetime import UTC, datetime

    from trading_platform.core.config import get_settings
    from trading_platform.marketdata.manual_import import import_manual_csv

    try:
        instrument_id = uuid.UUID(args.instrument)
    except ValueError:
        print("error: --instrument is not a UUID")
        return 2
    imports = get_settings().data.root / "imports"

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        from trading_platform.marketdata.parquet_store import HistoricalBarStore

        report = await import_manual_csv(
            factory,
            HistoricalBarStore(root),
            csv_path=Path(args.file),
            manifest_path=Path(args.manifest),
            instrument_id=instrument_id,
            now=datetime.now(UTC),
            accepted_dir=imports / "accepted",
            rejected_dir=imports / "rejected",
            official=bool(args.official),
            dry_run=not args.execute,
        )
        return {**asdict(report), "executed": bool(args.execute)}

    report = _with_factory(work)
    lines = [
        f"file            {report['data_file']}",
        f"symbol          {report['symbol']}  quality {report['quality']}",
        f"rows            {report['rows']} ({report['first_date']} .. {report['last_date']})",
    ]
    if report["reasons"]:
        lines += [f"refused         {reason}" for reason in report["reasons"]]
        if report["executed"] and report["symbol"] is not None:
            lines.append(f"moved to        {imports / 'rejected'}")
    elif report["executed"]:
        lines += [
            f"bars stored     {report['bars_written']}",
            f"kept at         {report['stored_at']}",
        ]
    else:
        lines.append("dry run: every check passed; nothing was stored or moved (add --execute)")
    _emit(report, args.json, lines)
    return 1 if report["reasons"] else 0


def _raw_cap_bytes() -> int:
    from trading_platform.core.config import get_settings

    return get_settings().market_data_raw_max_local_gb * 1024**3


def _raw_root() -> Path:
    from trading_platform.core.config import get_settings
    from trading_platform.marketdata.raw_artifacts import RAW_SUBPATH

    return get_settings().data.root.joinpath(*RAW_SUBPATH)


async def _raw_artifact_check(factory: async_sessionmaker[AsyncSession]) -> str:
    """Informational: the raw tree against its cap (warn at 85% like the Parquet tree)."""

    from trading_platform.marketdata.disk import DiskReport
    from trading_platform.marketdata.raw_artifacts import RawArtifactStore

    try:
        used = RawArtifactStore(_raw_root()).size_bytes()
        report = DiskReport(used_bytes=used, cap_bytes=_raw_cap_bytes())
    except Exception as exc:  # noqa: BLE001 - reported, not raised
        return f"FAILED: {type(exc).__name__}"
    if report.level.value == "OK":
        return f"ok: {report.describe()}"
    return f"WARNING: {report.describe()} (market-data raw-artifacts --prune)"


def _cmd_raw_artifacts(args: argparse.Namespace) -> int:
    """Report the raw artifact tree; with ``--prune`` plan (and with ``--execute`` carry out) the
    removal of the oldest artifacts whose window is verified against canonical bars, while the tree
    is over its cap. Nothing is deleted otherwise (ADR-0086)."""

    from datetime import UTC, datetime

    from trading_platform.marketdata.raw_artifacts import (
        RawArtifactStore,
        execute_prune,
        plan_prune,
        prune_candidates,
    )

    if args.execute and not args.prune:
        print("error: --execute needs --prune")
        return 2
    cap = _raw_cap_bytes()
    raw_root = _raw_root()

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        store = RawArtifactStore(raw_root)
        total = store.size_bytes()
        async with factory() as session:
            candidates = await prune_candidates(session)
        report: dict[str, Any] = {
            "root": str(raw_root),
            "live_artifacts": len(candidates),
            "unverified_artifacts": sum(1 for c in candidates if not c.verified),
            "tree_bytes": total,
            "cap_bytes": cap,
            "over_cap_bytes": max(0, total - cap),
            "mutated": False,
        }
        if not args.prune:
            return report
        plan = plan_prune(candidates, total_bytes=total, cap_bytes=cap)
        report.update(
            would_delete=len(plan.selected),
            would_free_bytes=sum(c.stored_bytes for c in plan.selected),
            kept_unverified=len(plan.kept_unverified),
            remaining_bytes=plan.remaining_bytes,
        )
        if args.execute:
            done = await execute_prune(factory, store, plan, now=datetime.now(UTC))
            report.update(
                deleted=done.deleted,
                freed_bytes=done.freed_bytes,
                skipped_mismatch=done.skipped_mismatch,
                mutated=done.deleted > 0,
            )
        return report

    report = _with_factory(work)
    lines = [
        f"root            {report['root']}",
        f"artifacts       {report['live_artifacts']} ({report['unverified_artifacts']} unverified)",
        f"tree            {report['tree_bytes']} bytes of a {report['cap_bytes']} byte cap",
    ]
    if args.prune:
        lines += [
            f"would delete    {report['would_delete']} ({report['would_free_bytes']} bytes)",
            f"kept unverified {report['kept_unverified']}",
        ]
        if args.execute:
            lines += [
                f"deleted         {report['deleted']} ({report['freed_bytes']} bytes)",
                *[f"mismatch        {path}" for path in report["skipped_mismatch"]],
            ]
        else:
            lines.append("dry run: nothing was deleted (add --execute)")
    _emit(report, args.json, lines)
    return 0


def _gap_row(gap: Any, now: Any) -> dict[str, Any]:
    from trading_platform.marketdata import gap_repair

    return {
        "gap_id": str(gap.gap_id),
        "instrument_id": str(gap.instrument_id),
        "provider_id": gap.provider_id,
        "feed_id": gap.feed_id,
        "reason": gap.reason,
        "status": gap.status,
        "start_ns": str(gap.start_ns),
        "end_ns": str(gap.end_ns),
        "repair_attempts": gap_repair.attempts_of(gap),
        "provider_attempts": gap_repair.provider_attempts_of(gap),
        "due": gap_repair.is_due(gap, now),
        "exhausted": gap_repair.is_exhausted(gap),
    }


def _cmd_repair_gaps(args: argparse.Namespace) -> int:
    """List the live gaps that are due for repair, or (``--execute``) repair them now through the
    provider's REST history. ``--gap`` names one gap and ignores its backoff and attempt limit: the
    operator's decision. The scanner in the live runtime queues the same repair automatically."""

    import uuid
    from datetime import UTC, datetime, timedelta

    from trading_platform.core.config import get_settings
    from trading_platform.marketdata import repository as repo
    from trading_platform.marketdata.backfill import BackfillRequest
    from trading_platform.marketdata.db_models import MarketDataGap
    from trading_platform.marketdata.disk import backfill_pause_reason
    from trading_platform.marketdata.gap_repair import (
        BASE_BACKOFF_SECONDS,
        MAX_AUTOMATIC_ATTEMPTS,
        REPAIRABLE_REASONS,
        default_provider_for,
        is_due,
        repair_gap,
    )
    from trading_platform.marketdata.providers.contracts import MarketDataProvider
    from trading_platform.marketdata.providers.errors import ProviderError
    from trading_platform.marketdata.ratelimit import RequestPriority
    from trading_platform.marketdata.raw_artifacts import RAW_SUBPATH, make_raw_sink
    from trading_platform.marketdata.shared_ratelimit import shared_budget_for

    if args.limit < 1:
        print("error: --limit must be at least 1")
        return 2
    try:
        wanted = uuid.UUID(args.gap) if args.gap else None
    except ValueError:
        print("error: --gap is not a UUID")
        return 2
    max_local_gb = get_settings().market_data_max_local_gb
    raw_root = get_settings().data.root.joinpath(*RAW_SUBPATH)

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        now = datetime.now(UTC)
        async with factory() as session:
            if wanted is not None:
                gap = await session.get(MarketDataGap, wanted)
                if gap is None:
                    return {"error": "gap not found"}
                gaps = [gap]
            else:
                found = await repo.repairable_gaps(
                    session,
                    reasons=REPAIRABLE_REASONS,
                    attempted_before=now - timedelta(seconds=BASE_BACKOFF_SECONDS),
                    max_provider_attempts=MAX_AUTOMATIC_ATTEMPTS,
                    limit=args.limit,
                )
                gaps = [g for g in found if is_due(g, now)]
        report: dict[str, Any] = {
            "gaps": [_gap_row(g, now) for g in gaps],
            "executed": bool(args.execute),
        }
        if not args.execute:
            return {**report, "mutated": False}

        async def provider_for(request: BackfillRequest) -> MarketDataProvider | None:
            return await default_provider_for(factory, request)

        results: list[dict[str, Any]] = []
        for gap in gaps:
            try:
                outcome = await repair_gap(
                    factory=factory,
                    bars_root=root,
                    provider_for=provider_for,
                    gap_id=gap.gap_id,
                    now=datetime.now(UTC),
                    budget_for=lambda provider_id: shared_budget_for(provider_id, factory),
                    priority=RequestPriority.USER_BACKFILL,
                    disk_guard=lambda: backfill_pause_reason(root, max_local_gb),
                    raw_sink=make_raw_sink(factory, raw_root, now=datetime.now(UTC)),
                )
                results.append(outcome.as_result())
            except ProviderError as exc:  # a retryable failure: said, and the next gap goes on
                results.append(
                    {
                        "gap_id": str(gap.gap_id),
                        "status": "ERROR",
                        "detail": f"{exc.category.value}: {exc.safe_message}",
                    }
                )
        return {**report, "results": results}

    report = _with_factory(work)
    if "error" in report:
        print(f"error: {report['error']}")
        return 2
    lines = [
        f"{g['status']:<24} {g['reason']:<14} {g['provider_id']}/{g['feed_id']} "
        f"{g['instrument_id']} [{g['start_ns']}, {g['end_ns']}) attempts "
        f"{g['repair_attempts']}/{g['provider_attempts']}"
        + (" EXHAUSTED" if g["exhausted"] else "")
        for g in report["gaps"]
    ] or ["no live gap is due for repair"]
    for result in report.get("results", []):
        lines.append(
            f"  -> {result['gap_id']}: {result['status']} {result.get('detail', '')}".rstrip()
        )
    if not report["executed"]:
        lines.append("dry run: nothing was contacted or changed (add --execute to repair)")
    _emit(report, args.json, lines)
    return 0


async def _gap_repair_check(factory: async_sessionmaker[AsyncSession]) -> str:
    """Informational: how many live gaps are unrepaired, and whether any used up its automatic
    attempts (those need an operator: ``repair-gaps --gap <id> --execute``)."""

    from collections import Counter

    from sqlalchemy import select

    from trading_platform.marketdata.db_models import MarketDataGap
    from trading_platform.marketdata.gap_repair import REPAIRABLE_REASONS, is_exhausted
    from trading_platform.marketdata.repository import UNFINISHED_GAP_STATUSES

    try:
        async with factory() as session:
            gaps = (
                (
                    await session.execute(
                        select(MarketDataGap).where(
                            MarketDataGap.reason.in_(REPAIRABLE_REASONS),
                            MarketDataGap.status.in_(UNFINISHED_GAP_STATUSES),
                        )
                    )
                )
                .scalars()
                .all()
            )
    except Exception as exc:  # noqa: BLE001 - reported, not raised
        return f"FAILED: {type(exc).__name__}"
    if not gaps:
        return "ok: no unrepaired live gaps"
    counts = Counter(g.status for g in gaps)
    summary = ", ".join(f"{n} {status}" for status, n in sorted(counts.items()))
    exhausted = sum(1 for g in gaps if is_exhausted(g))
    if exhausted:
        return (
            f"ATTENTION: {summary}; {exhausted} used up the automatic attempts "
            "(trading-platform market-data repair-gaps --gap <id> --execute)"
        )
    return f"ok: {summary} (the live runtime queues their repair)"


def _cmd_doctor(args: argparse.Namespace) -> int:
    """Local health checks only (no provider is contacted)."""

    import tempfile
    import uuid

    from sqlalchemy import text

    from trading_platform.core.config import get_settings, provider_credentials_present
    from trading_platform.marketdata.providers import registry

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        from trading_platform.marketdata.parquet_store import HistoricalBarStore

        checks: dict[str, str] = {}
        try:
            async with factory() as session:
                await session.execute(text("SELECT 1"))
            checks["database"] = "ok"
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            checks["database"] = f"FAILED: {type(exc).__name__}"
        checks["calendar_us_equity"] = await _calendar_check(factory)
        checks["live_gap_repair"] = await _gap_repair_check(factory)
        checks["raw_artifacts"] = await _raw_artifact_check(factory)
        checks["data_root_writable"] = _probe_writable(root)
        checks["disk_cap"] = _disk_cap_check(root, get_settings().market_data_max_local_gb)
        try:
            with tempfile.TemporaryDirectory() as scratch:
                empty = HistoricalBarStore(Path(scratch)).read_bars(
                    provider_id="x",
                    feed_id="x",
                    timeframe_seconds=60,
                    instrument_id=uuid.UUID(int=0),
                    start_ns=0,
                    end_ns=1,
                )
            checks["parquet_duckdb"] = "ok" if empty == [] else "FAILED: unexpected rows"
        except Exception as exc:  # noqa: BLE001
            checks["parquet_duckdb"] = f"FAILED: {type(exc).__name__}"
        return checks

    checks = _with_factory(work)
    settings = get_settings()
    present = provider_credentials_present(ALPACA_CREDENTIALS)
    configured = all(present.values())  # a boolean, never a value
    report = {
        "checks": checks,
        "alpaca_credentials_configured": configured,
        "adapters_registered": registry.registered_ids(),
        "data_root": str(settings.data.root),
        "note": "no provider was contacted",
    }
    lines = [f"  {name:<22} {state}" for name, state in checks.items()]
    lines += [
        f"  alpaca credentials     {'configured' if configured else 'not configured'}",
        f"  adapters registered    {report['adapters_registered'] or 'none in this build'}",
        "no provider was contacted",
    ]
    _emit(report, args.json, lines)
    return 0 if not any(v.startswith("FAILED") for v in checks.values()) else 1


# -- stream-test (M4.124): briefly drive a REAL live connection and report what arrived ---------
LIVE_ADAPTERS = frozenset({"coinbase_exchange"})


def _cmd_stream_test(args: argparse.Namespace) -> int:
    """Connects to a REAL provider socket for ``--seconds`` (public Coinbase feed: no secrets to
    print either way). A provider with no live adapter in this build is refused, never guessed
    at, matching ``backfill``'s own rule."""

    import uuid

    from trading_platform.data_sources.coinbase_gate import COINBASE_OFF, coinbase_allowed

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        from trading_platform.instruments.models import Instrument

        async with factory() as session:
            instrument = await session.get(Instrument, uuid.UUID(args.instrument))
        if instrument is None:
            return {"error": "instrument not found"}
        if args.provider not in LIVE_ADAPTERS:
            return {"error": f"no live adapter for {args.provider!r} in this build"}
        if not coinbase_allowed():
            return {"error": COINBASE_OFF}
        return await _stream_test_coinbase(instrument, args.seconds)

    report = _with_factory(work)
    if "error" in report:
        print(f"error: {report['error']}")
        return 2
    lines = [f"{key:<22}{value}" for key, value in report.items()]
    _emit(report, args.json, lines)
    return 0


async def _stream_test_coinbase(instrument: Any, seconds: int) -> dict[str, Any]:
    import time

    from trading_platform.marketdata.live_manager import LiveManager
    from trading_platform.marketdata.providers.coinbase_ws_transport import (
        PROVIDER_ID,
        CoinbaseWsTransport,
    )
    from trading_platform.marketdata.providers.messages import CoinbaseNormalizer
    from trading_platform.marketdata.subscriptions import StreamPriority, SubscriptionBudget

    symbol = instrument.display_symbol
    events_by_type = {"trade": 0, "quote": 0, "bar": 0}
    first_event_ns: int | None = None
    last_event_ns: int | None = None
    last_sequence: int | None = None
    last_trade_id: str | None = None

    class _Sink:
        def on_events(self, events: list[Any]) -> None:
            nonlocal first_event_ns, last_event_ns, last_sequence, last_trade_id
            for event in events:
                payload = event.trade or event.quote or event.bar
                kind = "trade" if event.trade else "quote" if event.quote else "bar"
                if payload is None:
                    continue  # LiveManager never forwards a bare "heartbeat" control event here
                events_by_type[kind] += 1
                if first_event_ns is None:
                    first_event_ns = payload.event_time_ns
                last_event_ns = payload.event_time_ns
                sequence = getattr(payload, "provider_sequence", None)
                if sequence is not None:
                    last_sequence = sequence
                if kind == "trade":
                    last_trade_id = payload.provider_trade_id

        def on_gap(self, gap: Any) -> None:
            pass  # counted on manager.status.sequence_gaps

        def on_state(self, state: Any) -> None:
            pass  # the state WHILE running is read directly off manager.status below

    class _CountingNormalizer:
        """``LiveManager`` strips heartbeat control events before they reach the sink (they are
        a pure liveness signal, never business data), so nothing downstream can count them —
        this thin wrapper counts them off the normalizer's own output instead of touching
        ``CoinbaseNormalizer`` itself."""

        def __init__(self, inner: CoinbaseNormalizer) -> None:
            self._inner = inner
            self.heartbeats = 0

        def normalize(self, message: Any, *, received_at_ns: int) -> Any:
            outcome = self._inner.normalize(message, received_at_ns=received_at_ns)
            self.heartbeats += sum(1 for e in outcome.events if e.control == "heartbeat")
            return outcome

        def reset_sequences(self) -> None:
            self._inner.reset_sequences()

    budget = SubscriptionBudget()
    budget.want(symbol, StreamPriority.ACTIVE_CHART)
    normalizer = _CountingNormalizer(
        CoinbaseNormalizer(
            lambda candidate: instrument.instrument_id if candidate == symbol else None,
            clock_ns=time.time_ns,
        )
    )
    manager = LiveManager(
        transport_factory=CoinbaseWsTransport,
        normalizer=normalizer,
        budget=budget,
        sink=_Sink(),
        clock_ns=time.time_ns,
    )
    run_task = asyncio.ensure_future(manager.run())
    await asyncio.sleep(seconds)
    # snapshot BEFORE stop(): run()'s own last act is always to set DISCONNECTED, which would
    # otherwise hide whatever the connection was actually doing for the whole test
    state_while_running = manager.status.state.value
    manager.stop()
    try:
        await asyncio.wait_for(asyncio.shield(run_task), timeout=10)
    except (TimeoutError, asyncio.CancelledError):
        pass
    now = time.time_ns()
    return {
        "mapping": f"{instrument.instrument_id} -> {PROVIDER_ID}:{symbol}",
        "provider_feed": f"{PROVIDER_ID}/ws",
        "connection_state": state_while_running,
        "events_by_type": events_by_type,
        "first_event_at_ns": first_event_ns,
        "last_event_at_ns": last_event_ns,
        "observed_event_age_seconds": (
            round((now - last_event_ns) / 1_000_000_000, 3) if last_event_ns is not None else None
        ),
        "parser_errors": manager.status.quarantined,
        "disconnects": manager.status.reconnects,
        "last_sequence": last_sequence,
        "gaps": manager.status.sequence_gaps,
        "heartbeat_count": normalizer.heartbeats,
        "last_trade_id": last_trade_id,
    }


# -- reference-data refresh (M4.30, M4.31, M4.122): a REAL fetch of ECB/Treasury -----------------
_REFERENCE_USER_AGENT = "trading-platform-research/0.1"


def _cmd_reference_refresh(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime

    from trading_platform.core.config import get_settings
    from trading_platform.data_sources.config_loader import load_registry_from_yaml
    from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
    from trading_platform.marketdata.reference import ECB_PROVIDER, TREASURY_PROVIDER
    from trading_platform.marketdata.reference_fetch import (
        DEFAULT_ECB_LOOKBACK_DAYS,
        refresh_ecb,
        refresh_treasury,
        registry_host,
    )

    settings = get_settings()
    registry = load_registry_from_yaml(settings.data.source_config)
    sources = [ECB_PROVIDER, TREASURY_PROVIDER] if args.all else [args.source]
    now = datetime.now(UTC)
    hosts: set[str] = set()
    if ECB_PROVIDER in sources:
        hosts.add(registry_host(registry, ECB_PROVIDER, "rest"))
    if TREASURY_PROVIDER in sources:
        hosts.add(registry_host(registry, TREASURY_PROVIDER, "csv"))

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        async with (
            HttpDirectoryFetcher(allowed_hosts=hosts, user_agent=_REFERENCE_USER_AGENT) as fetcher,
            factory() as session,
        ):
            reports = []
            if ECB_PROVIDER in sources:
                reports.append(
                    await refresh_ecb(
                        session,
                        fetcher,
                        registry,
                        now=now,
                        lookback_days=args.days or DEFAULT_ECB_LOOKBACK_DAYS,
                    )
                )
            if TREASURY_PROVIDER in sources:
                reports.append(
                    await refresh_treasury(session, fetcher, registry, now=now, year=args.year)
                )
            await session.commit()
            return reports

    reports = _with_factory(work)
    print(_format_reference_reports(reports, args.json))
    return 0 if all(r.error is None for r in reports) else 1


def _format_reference_reports(reports: list[Any], as_json: bool) -> str:
    from dataclasses import asdict

    # asdict() already recurses into the nested ReferenceWrite field; no second conversion needed
    payload = [asdict(r) for r in reports]
    if as_json:
        return json.dumps(payload, indent=2, sort_keys=True, default=str)
    lines = []
    for row in payload:
        if row["error"] is not None:
            lines.append(f"{row['source']:<12} ERROR: {row['error']}")
        elif not row["fetched"]:
            lines.append(f"{row['source']:<12} not modified since the last fetch")
        else:
            write = row["write"]
            lines.append(
                f"{row['source']:<12} rows={row['total_rows']} unparsable={row['unparsable']} "
                f"new={write['new']} revised={write['revised']} unchanged={write['unchanged']}"
            )
    return "\n".join(lines)
