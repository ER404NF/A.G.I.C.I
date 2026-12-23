"""``trading-platform news ...`` (M9.42 steps 2, 20, 36): run and watch the news collector.

* ``sources sync``   write ``config/news_sources.yaml`` to the database (validates it first)
* ``sources list``   every configured feed with its health, last poll and last new item
* ``poll``           one cycle: poll every feed that is due (``--force``: every feed)
* ``watch``          the same, repeatedly, until interrupted (``--cycles`` bounds it)
* ``link``           correct which company or instrument an event is about (M9.17): ``list``,
                     ``add`` (a person checked) and ``retract`` (the link was wrong); always with a
                     note, always audited, nothing deleted
* ``aliases``        the names a company or instrument goes by in text (M9.19): ``add``, ``list``
                     and ``retire``; with a basis or note, always audited, nothing deleted
* ``evidence``       the structured evidence an AI would receive for an event (M9.29), as of a
                     moment; outside text sits under ``untrusted`` and is data, not instructions
* ``schedule``       the calendar of things that are going to happen (M9.22): ``add``, ``revise``,
                     ``cancel`` and ``list``; every recording audited, none editing an earlier one
* ``discovery``      what GDELT is asked (M9.8): ``add`` a standing query of a class (PORTFOLIO,
                     ACTIVE_CHART, WATCHLIST, MACRO, GEOPOLITICAL, USER_SAVED, AI_RESEARCH),
                     ``list``, ``disable``/``enable`` (with a note) and ``run``; audited. What it
                     finds is a lead, never an authority, and runs after the official feeds
* ``macro``          the numbers of macro releases (M9.23): ``add`` an actual, a previous, a revised
                     previous or a consensus (a separate source's forecast, written by a person),
                     ``list`` a series' releases with the surprise only where it can be said, and
                     ``series``; every recording audited, none editing an earlier one
* ``duplicates``     items that look like the same story told by several publishers (M9.16,
                     M9.17): groups of certain duplicates and, on request, the doubtful pairs;
                     it only reports, nothing is merged
* ``export``         a point-in-time dataset (M9.42 step 39): everything known by a moment, as
                     JSON lines with the time each record became available, a manifest and a hash;
                     nothing later is written, and an existing directory is never overwritten
* ``export-verify``  recheck an export directory: hashes, counts, order and look-ahead
* ``resolve``        tie events to the companies and instruments their text names, from the alias
                     registry and the listing symbols; a doubt links nothing
* ``classify``       type the items a feed or a headline rule can identify and make them events
* ``doctor``         one line per M9.45 gate, each from a check that ran (nothing is fetched)
* ``filings``        turn the SEC filings M8 holds into news items, events and company links (M9.5)
* ``find``           look up items by headline or source, to get an id
* ``mark``           record that a source corrected, retracted or deleted an item (M9.18), or undo
                     such a record; always with a note, and it adds a version instead of editing one

Polling is polite by construction (conditional requests, backoff, a circuit breaker per feed, a gap
between requests to one host) and only ever reads public feeds named in the config file. Exit status
is 1 when a feed that was polled failed, so the commands compose in scripts.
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

from trading_platform.news.taxonomy import (
    DISCOVERY_CLASSES,
    DISCOVERY_TIMESPANS,
    MACRO_KINDS,
    MACRO_UNITS,
    QUERY_ORIGINS,
    SEASONAL_ADJUSTMENTS,
)

RAW_SUBPATH = ("raw", "news")  # data/raw/<provider>/ (M0.31)
CONFIG_NAME = "news_sources.yaml"

# A test seam: an httpx transport that replaces the network. Typed Any because only
# ``data_sources`` may import an HTTP client (M1.32 rule 11).
_transport: Any = None

# what a person may record, as typed on the command line (M9.18)
MARKS = {
    "corrected": "CORRECTED",
    "retracted": "RETRACTED",
    "deleted-at-source": "DELETED_AT_SOURCE",
    "restored": "RESTORED",
}


def register(subparsers: Any) -> None:
    group = subparsers.add_parser(
        "news", help="News and event collector: sources, polling, health (M9)."
    )
    group.add_argument("--json", action="store_true", help="Machine-readable output.")
    group.add_argument("--config", type=Path, default=None, help="Path to news_sources.yaml.")
    commands = group.add_subparsers(dest="news_command", required=True)

    sources = commands.add_parser("sources", help="The source registry.")
    source_commands = sources.add_subparsers(dest="sources_command", required=True)
    source_commands.add_parser("sync", help="Write the config file to the database.").set_defaults(
        func=_cmd_sources_sync
    )
    source_commands.add_parser("list", help="Every feed with its health.").set_defaults(
        func=_cmd_sources_list
    )

    poll = commands.add_parser("poll", help="Poll the feeds that are due, once.")
    poll.add_argument("--source", default=None, help="Only this source id.")
    poll.add_argument("--force", action="store_true", help="Poll every feed, due or not.")
    poll.set_defaults(func=_cmd_poll)

    watch = commands.add_parser("watch", help="Poll repeatedly until interrupted.")
    watch.add_argument("--source", default=None, help="Only this source id.")
    watch.add_argument("--cycle-seconds", type=int, default=60, help="Pause between cycles.")
    watch.add_argument("--cycles", type=int, default=None, help="Stop after this many cycles.")
    watch.set_defaults(func=_cmd_watch)

    link = commands.add_parser("link", help="Correct what an event is about (audited).")
    link_commands = link.add_subparsers(dest="link_command", required=True)
    link_list = link_commands.add_parser("list", help="Every link of an event, retracted too.")
    target = link_list.add_mutually_exclusive_group(required=True)
    target.add_argument("--event", default=None, help="The event id.")
    target.add_argument("--news", default=None, help="An item id: its event.")
    link_list.set_defaults(func=_cmd_link_list)
    link_add = link_commands.add_parser("add", help="Record that the event IS about an entity.")
    link_add.add_argument("event_id")
    who = link_add.add_mutually_exclusive_group(required=True)
    who.add_argument("--issuer", default=None, help="The issuer id.")
    who.add_argument("--instrument", default=None, help="The instrument id.")
    link_add.add_argument("--note", required=True, help="Why: what you checked, and where.")
    link_add.set_defaults(func=_cmd_link_add)
    link_retract = link_commands.add_parser("retract", help="Record that a link was wrong.")
    link_retract.add_argument("link_id")
    link_retract.add_argument("--note", required=True, help="Why it was wrong.")
    link_retract.set_defaults(func=_cmd_link_retract)

    aliases = commands.add_parser(
        "aliases", help="The names a company goes by in text (M9.19; audited)."
    )
    alias_commands = aliases.add_subparsers(dest="alias_command", required=True)
    alias_add = alias_commands.add_parser(
        "add", help="Register a name for a company or instrument."
    )
    alias_who = alias_add.add_mutually_exclusive_group(required=True)
    alias_who.add_argument("--issuer", default=None, help="The issuer id.")
    alias_who.add_argument("--instrument", default=None, help="The instrument id.")
    alias_add.add_argument("--alias", required=True, help="The name, as it is written in text.")
    alias_add.add_argument(
        "--kind",
        default="TRADE_NAME",
        choices=["LEGAL_NAME", "TRADE_NAME", "FORMER_NAME", "ABBREVIATION"],
    )
    alias_add.add_argument(
        "--from", dest="valid_from", required=True, help="First day (YYYY-MM-DD)."
    )
    alias_add.add_argument("--to", dest="valid_to", default=None, help="Last day it applied.")
    alias_add.add_argument(
        "--ambiguous",
        action="store_true",
        help="Also an ordinary word: links only when the text names the company another way.",
    )
    alias_add.add_argument("--basis", required=True, help="Where the name comes from.")
    alias_add.set_defaults(func=_cmd_alias_add)
    alias_list = alias_commands.add_parser("list", help="Every name, ended ones included.")
    alias_list.add_argument("--issuer", default=None, help="Only this issuer's names.")
    alias_list.add_argument("--instrument", default=None, help="Only this instrument's names.")
    alias_list.add_argument("--on", default=None, help="Only names that applied on this day.")
    alias_list.set_defaults(func=_cmd_alias_list)
    alias_retire = alias_commands.add_parser("retire", help="End a name: say its last day.")
    alias_retire.add_argument("alias_id")
    alias_retire.add_argument("--last-day", required=True, help="The last day it applied.")
    alias_retire.add_argument("--note", required=True, help="Why it ended.")
    alias_retire.set_defaults(func=_cmd_alias_retire)

    evidence = commands.add_parser(
        "evidence", help="The evidence an AI would receive for an event, as of a moment (M9.29)."
    )
    evidence.add_argument("event_id")
    evidence.add_argument(
        "--as-of", dest="as_of", default=None, help="The decision time (default: now)."
    )
    evidence.add_argument(
        "--prompt", action="store_true", help="Show it as it would be given to a model."
    )
    evidence.set_defaults(func=_cmd_evidence)

    schedule = commands.add_parser(
        "schedule", help="The calendar of scheduled events, point in time (M9.22; audited)."
    )
    schedule_commands = schedule.add_subparsers(dest="schedule_command", required=True)
    sched_add = schedule_commands.add_parser("add", help="Put an entry on the calendar.")
    sched_add.add_argument("--key", required=True, help="Its permanent name, e.g. fomc-2026-12.")
    sched_add.add_argument("--title", required=True)
    sched_add.add_argument(
        "--type", dest="event_type", default=None, help="The event type it should become (M9.20)."
    )
    sched_add.add_argument("--issuer", default=None, help="The company it is about, if any.")
    _schedule_when(sched_add)
    sched_add.add_argument("--status", choices=["EXPECTED", "CONFIRMED"], default="CONFIRMED")
    _schedule_basis(sched_add, "Where the schedule comes from.")
    sched_add.set_defaults(func=_cmd_schedule_add)
    sched_revise = schedule_commands.add_parser(
        "revise", help="Record that the calendar now says something different."
    )
    sched_revise.add_argument("key")
    sched_revise.add_argument("--start", default=None, help="The new start (default: unchanged).")
    sched_revise.add_argument("--end", default=None, help="The new end (default: unchanged).")
    sched_revise.add_argument(
        "--exact", action="store_true", help="Drop the end: it is now an exact moment."
    )
    sched_revise.add_argument("--status", choices=["EXPECTED", "CONFIRMED"], default=None)
    _schedule_basis(sched_revise, "Where the change comes from.")
    sched_revise.add_argument("--note", default=None, help="Why it changed.")
    sched_revise.set_defaults(func=_cmd_schedule_revise)
    sched_cancel = schedule_commands.add_parser("cancel", help="Record that it will not happen.")
    sched_cancel.add_argument("key")
    _schedule_basis(sched_cancel, "Where the cancellation comes from.")
    sched_cancel.add_argument("--note", default=None, help="Why it was cancelled.")
    sched_cancel.set_defaults(func=_cmd_schedule_cancel)
    sched_list = schedule_commands.add_parser("list", help="The calendar as it stood.")
    sched_list.add_argument("--from", dest="window_from", default=None)
    sched_list.add_argument("--to", dest="window_to", default=None)
    sched_list.add_argument("--as-of", dest="as_of", default=None, help="The calendar as of then.")
    sched_list.add_argument("--all", action="store_true", help="Cancelled entries too.")
    sched_list.set_defaults(func=_cmd_schedule_list)

    discovery = commands.add_parser(
        "discovery", help="What GDELT is asked: standing queries by class (M9.8; audited)."
    )
    discovery_commands = discovery.add_subparsers(dest="discovery_command", required=True)
    discovery_add = discovery_commands.add_parser("add", help="Register a standing query.")
    discovery_add.add_argument(
        "--class", dest="query_class", required=True, choices=DISCOVERY_CLASSES
    )
    discovery_add.add_argument(
        "--query",
        required=True,
        help='The terms, e.g. "Federal Reserve" (quoted) or (Apple OR AAPL).',
    )
    discovery_add.add_argument("--domain", default=None, help="Only this publisher (reuters.com).")
    discovery_add.add_argument("--timespan", default="24h", choices=DISCOVERY_TIMESPANS)
    discovery_add.add_argument("--max-records", type=int, default=50, help="1 to 250.")
    discovery_add.add_argument(
        "--interval-minutes", type=int, default=60, help="At most this often (at least 15)."
    )
    discovery_add.add_argument(
        "--origin", default="PERSON", choices=QUERY_ORIGINS, help="AI may add AI_RESEARCH only."
    )
    discovery_add.add_argument("--note", default=None, help="Why this question is worth asking.")
    discovery_add.set_defaults(func=_cmd_discovery_add)
    discovery_list = discovery_commands.add_parser(
        "list", help="Every query, switched-off ones too."
    )
    discovery_list.set_defaults(func=_cmd_discovery_list)
    for verb, past in (("disable", "off"), ("enable", "on")):
        toggle = discovery_commands.add_parser(verb, help=f"Switch a query {past}.")
        toggle.add_argument("query_id")
        toggle.add_argument("--note", required=True, help="Why.")
        toggle.set_defaults(func=_cmd_discovery_toggle, enable=verb == "enable")
    discovery_run = discovery_commands.add_parser(
        "run", help="Ask GDELT the queries that are due, once (highest class first)."
    )
    discovery_run.add_argument("--force", action="store_true", help="Every enabled query now.")
    discovery_run.add_argument(
        "--class", dest="query_class", default=None, choices=DISCOVERY_CLASSES
    )
    discovery_run.set_defaults(func=_cmd_discovery_run)

    macro = commands.add_parser(
        "macro", help="Macro release values: actual, previous, consensus, surprise (M9.23)."
    )
    macro_commands = macro.add_subparsers(dest="macro_command", required=True)
    macro_add = macro_commands.add_parser("add", help="Record one number (never edits an earlier).")
    macro_add.add_argument("--series", required=True, help="A key such as us.cpi.yoy.")
    macro_add.add_argument("--kind", required=True, choices=MACRO_KINDS)
    macro_add.add_argument("--period", required=True, help="2026, 2026-09, 2026-Q3 or 2026-09-15.")
    macro_add.add_argument(
        "--release-period",
        default=None,
        help="For previous and revised previous: the period of the release that stated it.",
    )
    macro_add.add_argument("--value", required=True, help="A number.")
    macro_add.add_argument("--unit", required=True, choices=MACRO_UNITS)
    macro_add.add_argument("--adjustment", default="UNKNOWN", choices=SEASONAL_ADJUSTMENTS)
    macro_add.add_argument(
        "--release-time",
        required=True,
        help="When it was published (a consensus: when it was taken), with a zone.",
    )
    macro_add.add_argument(
        "--source", required=True, help="Who published it (for a consensus: the provider)."
    )
    macro_add.add_argument("--basis", required=True, help="Where you read it.")
    macro_add.add_argument("--url", default=None, help="The https page it is published on.")
    macro_add.add_argument("--news-id", default=None, help="The news item of the release.")
    macro_add.add_argument("--calendar-key", default=None, help="The calendar entry it belongs to.")
    macro_add.add_argument("--origin", default="PERSON", choices=QUERY_ORIGINS)
    macro_add.add_argument("--note", default=None)
    macro_add.set_defaults(func=_cmd_macro_add)
    macro_list = macro_commands.add_parser("list", help="The releases of a series, newest first.")
    macro_list.add_argument("--series", required=True)
    macro_list.add_argument(
        "--as-of", dest="as_of", default=None, help="What was recorded by then."
    )
    macro_list.add_argument("--limit", type=int, default=12)
    macro_list.set_defaults(func=_cmd_macro_list)
    macro_commands.add_parser("series", help="The series that have values.").set_defaults(
        func=_cmd_macro_series
    )

    duplicates = commands.add_parser(
        "duplicates",
        help="Report items that look like the same story from several publishers (M9.16).",
    )
    duplicates.add_argument(
        "--hours", type=int, default=48, help="Items first seen in the last N hours (default 48)."
    )
    duplicates.add_argument(
        "--possible", action="store_true", help="Also list the pairs a person should look at."
    )
    duplicates.set_defaults(func=_cmd_duplicates)

    export = commands.add_parser(
        "export",
        help="Write what was known as of a moment as a dataset (M9.42 step 39).",
    )
    export.add_argument(
        "--as-of",
        dest="as_of",
        default=None,
        help="The moment, with a time zone (default: now). Nothing available after it is written.",
    )
    export.add_argument("--out", required=True, help="An empty or missing directory.")
    export.set_defaults(func=_cmd_export)

    export_verify = commands.add_parser(
        "export-verify", help="Recheck an export directory: hashes, counts, order, look-ahead."
    )
    export_verify.add_argument("directory")
    export_verify.set_defaults(func=_cmd_export_verify)

    resolve_cmd = commands.add_parser(
        "resolve",
        help="Tie events to the companies their text names (M9.19). Safe to repeat.",
    )
    resolve_cmd.add_argument(
        "--limit", type=int, default=None, help="Only the newest N events (default: all)."
    )
    resolve_cmd.set_defaults(func=_cmd_resolve)

    commands.add_parser(
        "classify",
        help="Make events of the items the feeds and headline rules can type (M9.20).",
    ).set_defaults(func=_cmd_classify)

    commands.add_parser(
        "doctor", help="Check the M9 gates against the stored data and the code (M9.45)."
    ).set_defaults(func=_cmd_doctor)

    filings = commands.add_parser(
        "filings",
        help="Turn the SEC filings already stored (M8) into news items, events and links.",
    )
    filings.add_argument("--issuer-id", default=None, help="Only this issuer.")
    filings.set_defaults(func=_cmd_filings)

    find = commands.add_parser("find", help="Look up news items by headline or source.")
    find.add_argument("--q", default=None, help="Text in the headline (not case sensitive).")
    find.add_argument("--source", default=None, help="Only this source id.")
    find.add_argument("--limit", type=int, default=20, help="How many to show (newest first).")
    find.set_defaults(func=_cmd_find)

    mark = commands.add_parser(
        "mark", help="Record a correction, retraction or deletion at the source, or undo one."
    )
    mark.add_argument("news_id", help="The item (see `news find`).")
    mark.add_argument(
        "status", choices=sorted(MARKS), help="What the source did; `restored` undoes a mistake."
    )
    mark.add_argument("--note", required=True, help="Why: what the source said, and where.")
    mark.set_defaults(func=_cmd_mark)


def _config_path(args: argparse.Namespace) -> Path:
    if args.config is not None:
        return Path(args.config)
    from trading_platform.core.config import get_settings

    return Path(get_settings().data.source_config).parent / CONFIG_NAME


def _with_factory[T](work: Callable[[async_sessionmaker[AsyncSession], Path], Awaitable[T]]) -> T:
    from trading_platform.core.config import get_settings
    from trading_platform.db.engine import create_database_engine
    from trading_platform.db.session import create_session_factory

    settings = get_settings()

    async def _run() -> T:
        engine = create_database_engine(settings)
        try:
            return await work(
                create_session_factory(engine), settings.data.root.joinpath(*RAW_SUBPATH)
            )
        finally:
            await engine.dispose()

    return asyncio.run(_run())


def _utc(moment: Any) -> str | None:
    """Times are shown in UTC whatever zone the database session happens to use."""

    if moment is None:
        return None
    from datetime import UTC

    return str(moment.astimezone(UTC).isoformat(timespec="seconds"))


def _print(report: dict[str, Any], as_json: bool, lines: list[str]) -> None:
    print(
        json.dumps(report, indent=2, sort_keys=True, default=str) if as_json else "\n".join(lines)
    )


def _load(args: argparse.Namespace) -> Any:
    from trading_platform.news.registry import load_news_config

    return load_news_config(_config_path(args))


# -- sources sync -------------------------------------------------------------------------------
def _cmd_sources_sync(args: argparse.Namespace) -> int:
    from trading_platform.news.registry import sync_sources

    try:
        config = _load(args)
    except ValueError as exc:
        print(f"error: {exc}")
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            result = await sync_sources(session, config)
            await session.commit()
            return result

    result = _with_factory(work)
    lines = [
        f"{len(config.sources)} source(s) in the config: "
        f"{result.created} created, {result.updated} updated, {result.unchanged} unchanged",
    ]
    if result.disabled:
        lines.append(f"disabled (no longer in the config): {', '.join(result.disabled)}")
    _print(asdict(result), args.json, lines)
    return 0


# -- sources list -------------------------------------------------------------------------------
def _cmd_sources_list(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime

    from trading_platform.news.status import feed_statuses

    try:
        config = _load(args)
    except ValueError as exc:
        print(f"error: {exc}")
        return 2
    now = datetime.now(UTC)

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            return await feed_statuses(session, config, now)

    statuses = _with_factory(work)
    rows = [
        {
            "source_id": s.source_id,
            "feed_url": s.feed_url,
            "health": s.health.state.value,
            "reason": s.health.reason,
            "last_success_at": _utc(s.state.last_success_at),
            "last_new_item_at": _utc(s.state.last_new_item_at),
            "consecutive_failures": s.state.consecutive_failures,
            "circuit_open_until": _utc(s.state.circuit_open_until),
            "items_last_24h": s.items_last_24h,
            "failures_last_24h": s.failures_last_24h,
        }
        for s in statuses
    ]
    lines = []
    for row in rows:
        lines.append(f"{row['health']:<13} {row['source_id']:<14} {row['feed_url']}")
        lines.append(
            f"              {row['reason']}; last success {row['last_success_at'] or 'never'}, "
            f"last new item {row['last_new_item_at'] or 'never'}, "
            f"{row['items_last_24h']} new in 24h, {row['failures_last_24h']} failed poll(s)"
        )
    _print({"feeds": rows}, args.json, lines)
    return 0


# -- poll / watch -------------------------------------------------------------------------------
def _format_entries(entries: list[Any]) -> list[str]:
    lines = []
    for entry in entries:
        r = entry.result
        detail = (
            f"{r.items_seen} seen, {r.items_new} new, {r.items_revised} revised"
            if r.outcome.value == "OK"
            else (r.error or "")
        )
        lines.append(
            f"{r.outcome.value:<13} {entry.source_id:<14} {entry.feed_url}  {detail}".rstrip()
        )
    return lines


async def _cycle(
    factory: async_sessionmaker[AsyncSession],
    root: Path,
    config: Any,
    source: str | None,
    force: bool,
    on_error: Callable[[Any, Exception], None] | None = None,
) -> list[Any]:
    from trading_platform.core.clock import SystemClock
    from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
    from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
    from trading_platform.news.discovery import HOST, SOURCE_ID, query_url, run_discovery
    from trading_platform.news.feeds import MAX_FEED_BYTES
    from trading_platform.news.scheduler import CycleEntry, run_cycle

    await asyncio.to_thread(root.mkdir, parents=True, exist_ok=True)
    store = RawArtifactStore(root)
    async with HttpDirectoryFetcher(
        allowed_hosts=config.allowed_hosts(),
        user_agent=config.user_agent,
        max_bytes=MAX_FEED_BYTES,
        transport=_transport,
    ) as fetcher:
        entries: list[Any] = await run_cycle(
            factory,
            store,
            fetcher,
            config,
            clock=SystemClock(),
            only_source=source,
            force=force,
            on_error=on_error,
        )
    if source is None or source == SOURCE_ID:
        # discovery comes AFTER the official feeds, so it can never delay them (M9.8)
        async with HttpDirectoryFetcher(
            allowed_hosts={HOST}, user_agent=config.user_agent, transport=_transport
        ) as fetcher:
            # --force on every feed does not force every question: that takes --source gdelt
            found = await run_discovery(
                factory, store, fetcher, clock=SystemClock(), force=force and source is not None
            )
            entries += [CycleEntry(SOURCE_ID, query_url(d.query), d.result) for d in found]
    return entries


def _check_source(config: Any, source: str | None) -> str | None:
    known = {s.source_id for s in config.sources} | {"gdelt"}
    if source is not None and source not in known:
        return f"error: no source {source!r} in the config"
    return None


def _cmd_poll(args: argparse.Namespace) -> int:
    try:
        config = _load(args)
    except ValueError as exc:
        print(f"error: {exc}")
        return 2
    if (problem := _check_source(config, args.source)) is not None:
        print(problem)
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        return await _cycle(factory, root, config, args.source, args.force)

    entries = _with_factory(work)
    lines = _format_entries(entries) or ["nothing is due"]
    rows = [{"source_id": e.source_id, "feed_url": e.feed_url, **asdict(e.result)} for e in entries]
    _print({"polled": rows}, args.json, lines)
    failed = any(e.result.outcome.value in ("FETCH_FAILED", "PARSE_FAILED") for e in entries)
    return 1 if failed else 0


def _cmd_watch(args: argparse.Namespace) -> int:
    try:
        config = _load(args)
    except ValueError as exc:
        print(f"error: {exc}")
        return 2
    if (problem := _check_source(config, args.source)) is not None:
        print(problem)
        return 2
    if args.cycle_seconds < 5:
        print("error: --cycle-seconds must be at least 5")
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> int:
        done = failed = 0

        def report(where: str, exc: Exception) -> None:
            # the kind of error only: a database error's text can carry connection details
            print(f"ERROR         {where}  {type(exc).__name__}; trying again", flush=True)

        while args.cycles is None or done < args.cycles:
            # it runs for weeks unattended: a database restart or a full disk is waited out
            try:
                entries = await _cycle(
                    factory,
                    root,
                    config,
                    args.source,
                    False,
                    on_error=lambda plan, exc: report(plan.feed.url, exc),
                )
            except Exception as exc:  # noqa: BLE001
                failed += 1
                report("the cycle", exc)
            else:
                failed = 0
                # a paused feed is said once, by the failure that paused it
                shown = [e for e in entries if e.result.outcome.value != "CIRCUIT_OPEN"]
                for line in _format_entries(shown):
                    print(line, flush=True)
            done += 1
            if args.cycles is None or done < args.cycles:
                backoff = min(2 ** min(failed, 9), 300) if failed else 0
                await asyncio.sleep(max(args.cycle_seconds, backoff))
        return done

    try:
        _with_factory(work)
    except KeyboardInterrupt:
        print("stopped")
    return 0


# -- find / mark --------------------------------------------------------------------------------
def _cmd_find(args: argparse.Namespace) -> int:
    from sqlalchemy import select

    from trading_platform.news.models import NewsItem
    from trading_platform.news.search import ESCAPE, contains_pattern

    if args.limit < 1 or args.limit > 200:
        print("error: --limit must be between 1 and 200")
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> list[Any]:
        statement = select(NewsItem).order_by(NewsItem.first_observed_at.desc()).limit(args.limit)
        if args.q and args.q.strip():
            statement = statement.where(
                NewsItem.title.ilike(contains_pattern(args.q.strip()), escape=ESCAPE)
            )
        if args.source:
            statement = statement.where(NewsItem.source_id == args.source)
        async with factory() as session:
            return list((await session.execute(statement)).scalars())

    items = _with_factory(work)
    rows = [
        {
            "news_id": str(i.news_id),
            "source_id": i.source_id,
            "status": i.status,
            "first_observed_at": _utc(i.first_observed_at),
            "title": i.title,
        }
        for i in items
    ]
    lines = [
        f"{r['news_id']}  {r['first_observed_at']}  {r['status']:<17}  "
        f"{r['source_id']}: {r['title']}"
        for r in rows
    ] or ["no news items match"]
    _print({"items": rows}, args.json, lines)
    return 0


def _cmd_mark(args: argparse.Namespace) -> int:
    import uuid

    from trading_platform.core.clock import SystemClock
    from trading_platform.news.corrections import (
        StatusChangeError,
        record_status,
        restore_status,
    )

    try:
        news_id = uuid.UUID(args.news_id)
    except ValueError:
        print(f"error: {args.news_id!r} is not an item id (see `news find`)")
        return 2
    status = MARKS[args.status]
    now = SystemClock().now()

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            try:
                if status == "RESTORED":
                    change = await restore_status(session, news_id, note=args.note, observed_at=now)
                else:
                    change = await record_status(
                        session, news_id, status, note=args.note, observed_at=now
                    )
            except StatusChangeError as exc:
                return str(exc)
            await session.commit()
            return change

    result = _with_factory(work)
    if isinstance(result, str):
        print(f"error: {result}")
        return 2
    lines = [
        f"{news_id}: {result.previous_status} -> {result.status}, recorded as version "
        f"{result.revision_number} at {_utc(result.observed_at)}; every earlier version is kept"
    ]
    _print(
        {
            "news_id": str(news_id),
            "previous_status": result.previous_status,
            "status": result.status,
            "revision_number": result.revision_number,
            "observed_at": _utc(result.observed_at),
        },
        args.json,
        lines,
    )
    return 0


def _cmd_filings(args: argparse.Namespace) -> int:
    import uuid

    from trading_platform.core.clock import SystemClock
    from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
    from trading_platform.news.filing_events import bridge_filing_events

    issuer_id = None
    if args.issuer_id is not None:
        try:
            issuer_id = uuid.UUID(args.issuer_id)
        except ValueError:
            print(f"error: {args.issuer_id!r} is not an issuer id")
            return 2
    now = SystemClock().now()

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        async with factory() as session:
            result = await bridge_filing_events(
                session, RawArtifactStore(root), now=now, issuer_id=issuer_id
            )
            await session.commit()
            return result

    result = _with_factory(work)
    lines = [
        f"{result.items_new} new item(s), {result.items_revised} revised, "
        f"{result.items_unchanged} unchanged; {result.events_created} event(s) and "
        f"{result.links_created} company link(s) created"
    ]
    _print(asdict(result), args.json, lines)
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    from trading_platform.core.clock import SystemClock
    from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
    from trading_platform.news.doctor import Context, exit_code, run_doctor

    config = None
    config_error: str | None = None
    try:
        config = _load(args)
    except ValueError as exc:
        config_error = str(exc)
    now = SystemClock().now()

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        async with factory() as session:
            return await run_doctor(
                Context(session, RawArtifactStore(root), config, config_error, now)
            )

    checks = _with_factory(work)
    lines = ["M9 doctor", "---------"] + [
        f"[{c.state.value}] {c.name}" + (f": {c.detail}" if c.detail else "") for c in checks
    ]
    report = {
        "checks": [{"name": c.name, "state": c.state.value, "detail": c.detail} for c in checks],
        "failed": [c.name for c in checks if c.state.value == "FAIL"],
    }
    _print(report, args.json, lines)
    return exit_code(checks)


def _cmd_classify(args: argparse.Namespace) -> int:
    from trading_platform.news.event_typing import type_items

    try:
        config = _load(args)
    except ValueError as exc:
        print(f"error: {exc}")
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            result = await type_items(session, config)
            await session.commit()
            return result

    result = _with_factory(work)
    lines = [
        f"{result.looked_at} item(s) without an event looked at: {result.events_created} typed "
        f"and made events, {result.untyped} left untyped"
    ]
    _print(asdict(result), args.json, lines)
    return 0


# -- link list / add / retract ------------------------------------------------------------------
def _uuid_or_none(text: str | None, what: str) -> tuple[Any, str | None]:
    import uuid

    if text is None:
        return None, None
    try:
        return uuid.UUID(text), None
    except ValueError:
        return None, f"error: {text!r} is not a {what} id"


def _cmd_link_list(args: argparse.Namespace) -> int:
    from sqlalchemy import select

    from trading_platform.news.link_corrections import links_of
    from trading_platform.news.models import MarketEvent

    event_id, problem = _uuid_or_none(args.event, "event")
    news_id, news_problem = _uuid_or_none(args.news, "item")
    if problem or news_problem:
        print(problem or news_problem)
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            found = event_id
            if found is None:
                found = (
                    await session.execute(
                        select(MarketEvent.event_id).where(
                            MarketEvent.primary_source_news_id == news_id
                        )
                    )
                ).scalar_one_or_none()
                if found is None:
                    return None, []
            return found, await links_of(session, found)

    found, links = _with_factory(work)
    if found is None:
        print("error: that item is not the primary source of any event")
        return 2
    rows = [
        {
            "link_id": str(link.link_id),
            "entity_type": link.entity_type,
            "entity_id": str(link.entity_id),
            "method": link.method,
            "matched_value": link.matched_value,
            "created_at": _utc(link.created_at),
            "retracted_at": _utc(link.retracted_at),
            "note": link.note,
            "retraction_note": link.retraction_note,
        }
        for link in links
    ]
    lines = [
        f"{r['link_id']}  {r['entity_type']:<10} {r['entity_id']}  {r['method']}"
        + (f"  RETRACTED {r['retracted_at']}: {r['retraction_note']}" if r["retracted_at"] else "")
        for r in rows
    ] or ["this event has no links"]
    _print({"event_id": str(found), "links": rows}, args.json, lines)
    return 0


def _cmd_link_add(args: argparse.Namespace) -> int:
    from trading_platform.core.clock import SystemClock
    from trading_platform.news.link_corrections import LinkChangeError, add_link

    event_id, problem = _uuid_or_none(args.event_id, "event")
    issuer_id, issuer_problem = _uuid_or_none(args.issuer, "issuer")
    instrument_id, instrument_problem = _uuid_or_none(args.instrument, "instrument")
    if problem or issuer_problem or instrument_problem:
        print(problem or issuer_problem or instrument_problem)
        return 2
    now = SystemClock().now()

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            try:
                link = await add_link(
                    session,
                    event_id,
                    issuer_id=issuer_id,
                    instrument_id=instrument_id,
                    note=args.note,
                    now=now,
                )
            except LinkChangeError as exc:
                return str(exc)
            await session.commit()
            return link.link_id

    result = _with_factory(work)
    if isinstance(result, str):
        print(f"error: {result}")
        return 2
    _print(
        {"link_id": str(result), "event_id": str(event_id), "created_at": _utc(now)},
        args.json,
        [f"linked: {result} (available from {_utc(now)}; audited)"],
    )
    return 0


def _cmd_link_retract(args: argparse.Namespace) -> int:
    from trading_platform.core.clock import SystemClock
    from trading_platform.news.link_corrections import LinkChangeError, retract_link

    link_id, problem = _uuid_or_none(args.link_id, "link")
    if problem:
        print(problem)
        return 2
    now = SystemClock().now()

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            try:
                link = await retract_link(session, link_id, note=args.note, now=now)
            except LinkChangeError as exc:
                return str(exc)
            await session.commit()
            return link.link_id

    result = _with_factory(work)
    if isinstance(result, str):
        print(f"error: {result}")
        return 2
    _print(
        {"link_id": str(result), "retracted_at": _utc(now)},
        args.json,
        [f"retracted: {result} at {_utc(now)}; it stays on record, and an earlier view shows it"],
    )
    return 0


# -- aliases add / list / retire, resolve -------------------------------------------------------
def _date_or_none(text: str | None, what: str) -> tuple[Any, str | None]:
    from datetime import date

    if text is None:
        return None, None
    try:
        return date.fromisoformat(text), None
    except ValueError:
        return None, f"error: {text!r} is not a {what} (use YYYY-MM-DD)"


def _cmd_alias_add(args: argparse.Namespace) -> int:
    from trading_platform.core.clock import SystemClock
    from trading_platform.news.aliases import AliasError, add_alias

    issuer_id, issuer_problem = _uuid_or_none(args.issuer, "issuer")
    instrument_id, instrument_problem = _uuid_or_none(args.instrument, "instrument")
    first, first_problem = _date_or_none(args.valid_from, "first day")
    last, last_problem = _date_or_none(args.valid_to, "last day")
    problem = issuer_problem or instrument_problem or first_problem or last_problem
    if problem:
        print(problem)
        return 2
    now = SystemClock().now()

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            try:
                row = await add_alias(
                    session,
                    issuer_id=issuer_id,
                    instrument_id=instrument_id,
                    alias=args.alias,
                    kind=args.kind,
                    valid_from=first,
                    valid_to=last,
                    ambiguous=args.ambiguous,
                    basis=args.basis,
                    now=now,
                )
            except AliasError as exc:
                return str(exc)
            await session.commit()
            return row.alias_id

    result = _with_factory(work)
    if isinstance(result, str):
        print(f"error: {result}")
        return 2
    _print(
        {"alias_id": str(result), "alias": args.alias, "valid_from": args.valid_from},
        args.json,
        [f"registered: {result} ({args.alias!r} from {args.valid_from}; audited)"],
    )
    return 0


def _cmd_alias_list(args: argparse.Namespace) -> int:
    from trading_platform.news.aliases import list_aliases

    issuer_id, issuer_problem = _uuid_or_none(args.issuer, "issuer")
    instrument_id, instrument_problem = _uuid_or_none(args.instrument, "instrument")
    day, day_problem = _date_or_none(args.on, "day")
    problem = issuer_problem or instrument_problem or day_problem
    if problem:
        print(problem)
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            return await list_aliases(
                session, issuer_id=issuer_id, instrument_id=instrument_id, active_on=day
            )

    rows = [
        {
            "alias_id": str(a.alias_id),
            "entity_type": a.entity_type,
            "entity_id": str(a.issuer_id or a.instrument_id),
            "alias": a.alias,
            "kind": a.kind,
            "ambiguous": a.ambiguous,
            "valid_from": a.valid_from.isoformat(),
            "valid_to": a.valid_to.isoformat() if a.valid_to else None,
            "basis": a.basis,
        }
        for a in _with_factory(work)
    ]
    lines = [
        f"{r['alias_id']}  {r['entity_type']:<10} {r['entity_id']}  {r['alias']!r}"
        f"  {r['valid_from']}..{r['valid_to'] or 'now'}" + ("  AMBIGUOUS" if r["ambiguous"] else "")
        for r in rows
    ] or ["no names are registered"]
    _print({"aliases": rows}, args.json, lines)
    return 0


def _cmd_alias_retire(args: argparse.Namespace) -> int:
    from trading_platform.core.clock import SystemClock
    from trading_platform.news.aliases import AliasError, retire_alias

    alias_id, problem = _uuid_or_none(args.alias_id, "alias")
    last, last_problem = _date_or_none(args.last_day, "last day")
    if problem or last_problem:
        print(problem or last_problem)
        return 2
    now = SystemClock().now()

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            try:
                row = await retire_alias(session, alias_id, last_day=last, note=args.note, now=now)
            except AliasError as exc:
                return str(exc)
            await session.commit()
            return row.alias_id

    result = _with_factory(work)
    if isinstance(result, str):
        print(f"error: {result}")
        return 2
    _print(
        {"alias_id": str(result), "last_day": args.last_day},
        args.json,
        [f"ended: {result} (last day {args.last_day}; links it made stay on record; audited)"],
    )
    return 0


def _cmd_resolve(args: argparse.Namespace) -> int:
    from trading_platform.core.clock import SystemClock
    from trading_platform.news.entity_linking import resolve_events

    if args.limit is not None and args.limit < 1:
        print("error: --limit must be at least 1")
        return 2
    now = SystemClock().now()

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            report = await resolve_events(session, now=now, limit=args.limit)
            await session.commit()
            return report

    report = _with_factory(work)
    refused = dict(sorted(report.rejections.items()))
    _print(
        {
            "scanned": report.scanned,
            "links_added": report.links_added,
            "already_linked": report.already_linked,
            "refused": refused,
            "added": [
                {
                    "event_id": str(event_id),
                    "entity_type": entity_type,
                    "entity_id": str(entity_id),
                    "method": method,
                    "matched_value": matched,
                }
                for event_id, entity_type, entity_id, method, matched in report.added
            ],
        },
        args.json,
        [
            f"read {report.scanned} event(s): {report.links_added} link(s) added, "
            f"{report.already_linked} already there",
            "refused (a doubt links nothing): "
            + (", ".join(f"{k} x{v}" for k, v in refused.items()) or "nothing"),
        ],
    )
    return 0


# -- schedule add / revise / cancel / list ------------------------------------------------------
def _schedule_when(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--start", required=True, help="When, with a zone: 2026-12-16T19:00:00Z or an offset."
    )
    parser.add_argument(
        "--end", default=None, help="The end of a window (omit for an exact moment)."
    )


def _schedule_basis(parser: argparse.ArgumentParser, help_text: str) -> None:
    parser.add_argument("--basis", required=True, help=help_text)
    parser.add_argument("--url", default=None, help="An https:// page that says so.")
    parser.add_argument(
        "--published", default=None, help="When the publisher says it published it (with a zone)."
    )


def _moment_or_none(text: str | None, what: str) -> tuple[Any, str | None]:
    from datetime import datetime

    if text is None:
        return None, None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None, f"error: {text!r} is not a {what} (use 2026-12-16T19:00:00Z)"
    if moment.tzinfo is None:
        return None, f"error: {what} {text!r} needs a time zone (end it with Z or +hh:mm)"
    return moment, None


def _issuer_or_error(text: str | None) -> tuple[Any, str | None]:
    return _uuid_or_none(text, "issuer")


def _record_schedule(args: argparse.Namespace, build: Callable[..., Awaitable[Any]]) -> int:
    from trading_platform.core.clock import SystemClock
    from trading_platform.news.schedule import ScheduleError

    now = SystemClock().now()

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            try:
                revision = await build(session, now)
            except ScheduleError as exc:
                return str(exc)
            await session.commit()
            return revision

    result = _with_factory(work)
    if isinstance(result, str):
        print(f"error: {result}")
        return 2
    end = _utc(result.window_end) if result.window_end else None
    when = f"{_utc(result.window_start)}" + (f" to {end}" if end else "")
    _print(
        {
            "revision_number": result.revision_number,
            "status": result.status,
            "window_start": _utc(result.window_start),
            "window_end": end,
            "observed_at": _utc(result.observed_at),
        },
        args.json,
        [f"recorded revision {result.revision_number}: {result.status}, {when} (audited)"],
    )
    return 0


def _cmd_schedule_add(args: argparse.Namespace) -> int:
    from trading_platform.news.schedule import create_scheduled_event

    issuer_id, issuer_problem = _issuer_or_error(args.issuer)
    start, start_problem = _moment_or_none(args.start, "start")
    end, end_problem = _moment_or_none(args.end, "end")
    published, published_problem = _moment_or_none(args.published, "published time")
    problem = issuer_problem or start_problem or end_problem or published_problem
    if problem:
        print(problem)
        return 2

    async def build(session: AsyncSession, now: Any) -> Any:
        return await create_scheduled_event(
            session,
            calendar_key=args.key,
            title=args.title,
            expected_event_type=args.event_type,
            issuer_id=issuer_id,
            start=start,
            end=end,
            status=args.status,
            basis=args.basis,
            source_url=args.url,
            source_published_at=published,
            now=now,
        )

    return _record_schedule(args, build)


def _cmd_schedule_revise(args: argparse.Namespace) -> int:
    from trading_platform.news.schedule import current_revision, revise_scheduled_event

    start, start_problem = _moment_or_none(args.start, "start")
    end, end_problem = _moment_or_none(args.end, "end")
    published, published_problem = _moment_or_none(args.published, "published time")
    problem = start_problem or end_problem or published_problem
    if problem:
        print(problem)
        return 2
    if args.exact and args.end:
        print("error: --exact and --end say opposite things")
        return 2

    async def build(session: AsyncSession, now: Any) -> Any:
        _event, current = await current_revision(session, args.key)
        return await revise_scheduled_event(
            session,
            args.key,
            start=start or current.window_start,
            end=None if args.exact else (end or current.window_end),
            status=args.status or current.status,
            basis=args.basis,
            source_url=args.url,
            source_published_at=published,
            note=args.note,
            now=now,
        )

    return _record_schedule(args, build)


def _cmd_schedule_cancel(args: argparse.Namespace) -> int:
    from trading_platform.news.schedule import current_revision, revise_scheduled_event

    published, published_problem = _moment_or_none(args.published, "published time")
    if published_problem:
        print(published_problem)
        return 2

    async def build(session: AsyncSession, now: Any) -> Any:
        _event, current = await current_revision(session, args.key)
        return await revise_scheduled_event(
            session,
            args.key,
            start=current.window_start,
            end=current.window_end,
            status="CANCELLED",
            basis=args.basis,
            source_url=args.url,
            source_published_at=published,
            note=args.note,
            now=now,
        )

    return _record_schedule(args, build)


def _cmd_schedule_list(args: argparse.Namespace) -> int:
    from trading_platform.news.schedule import list_scheduled

    first, first_problem = _moment_or_none(args.window_from, "from")
    last, last_problem = _moment_or_none(args.window_to, "to")
    as_of, as_of_problem = _moment_or_none(args.as_of, "as-of time")
    problem = first_problem or last_problem or as_of_problem
    if problem:
        print(problem)
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            return await list_scheduled(
                session,
                as_of=as_of,
                window_from=first,
                window_to=last,
                include_cancelled=args.all,
                limit=200,
            )

    rows = [
        {
            "calendar_key": v.event.calendar_key,
            "title": v.event.title,
            "status": v.current.status,
            "window_start": _utc(v.current.window_start),
            "window_end": _utc(v.current.window_end) if v.current.window_end else None,
            "revision_number": v.current.revision_number,
            "recorded_at": _utc(v.current.observed_at),
        }
        for v in _with_factory(work)[:200]
    ]
    lines = [
        f"{r['window_start']}"
        + (f" to {r['window_end']}" if r["window_end"] else "")
        + f"  {r['status']:<9} {r['calendar_key']}  {r['title']}"
        + (f"  (revision {r['revision_number']})" if r["revision_number"] > 1 else "")
        for r in rows
    ] or ["the calendar is empty"]
    _print({"scheduled_events": rows}, args.json, lines)
    return 0


# -- export --------------------------------------------------------------------------------------
def _cmd_export(args: argparse.Namespace) -> int:
    from trading_platform.core.clock import SystemClock
    from trading_platform.news.pit_export import ExportError, export_as_of

    as_of, problem = _moment_or_none(args.as_of, "as-of time")
    if problem:
        print(problem)
        return 2
    cutoff = as_of or SystemClock().now()
    out = Path(args.out)

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            return await export_as_of(session, cutoff, out)

    try:
        manifest = _with_factory(work)
    except ExportError as exc:
        print(f"error: {exc}")
        return 2
    counts = ", ".join(f"{n} {name.removesuffix('.jsonl')}" for name, n in _counts(manifest))
    lines = [
        f"exported what was known at {manifest['as_of']} to {out}",
        f"  {counts}",
        f"  dataset sha256 {manifest['dataset_sha256']}",
    ]
    _print(manifest, args.json, lines)
    return 0


def _counts(manifest: dict[str, Any]) -> list[tuple[str, int]]:
    return [(name, entry["records"]) for name, entry in sorted(manifest["files"].items())]


def _cmd_export_verify(args: argparse.Namespace) -> int:
    from trading_platform.news.pit_export import verify_export

    directory = Path(args.directory)
    if not directory.is_dir():
        print(f"error: {directory} is not a directory")
        return 2
    problems = verify_export(directory)
    report = {"directory": str(directory), "problems": problems, "ok": not problems}
    _print(
        report, args.json, problems or [f"{directory}: whole, in order and nothing from the future"]
    )
    return 1 if problems else 0


# -- macro ---------------------------------------------------------------------------------------
def _cmd_macro_add(args: argparse.Namespace) -> int:
    from trading_platform.core.clock import SystemClock
    from trading_platform.news.macro import MacroError, add_value

    released, problem = _moment_or_none(args.release_time, "release time")
    news_id, news_problem = _uuid_or_none(args.news_id, "news item")
    if problem or news_problem:
        print(problem or news_problem)
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            try:
                row = await add_value(
                    session,
                    series_key=args.series,
                    kind=args.kind,
                    period=args.period,
                    release_period=args.release_period,
                    value=args.value,
                    unit=args.unit,
                    seasonal_adjustment=args.adjustment,
                    release_time=released,
                    source_name=args.source,
                    basis=args.basis,
                    source_url=args.url,
                    news_id=news_id,
                    calendar_key=args.calendar_key,
                    origin=args.origin,
                    note=args.note,
                    now=SystemClock().now(),
                )
            except MacroError as exc:
                return str(exc)
            await session.commit()
            return row

    result = _with_factory(work)
    if isinstance(result, str):
        print(f"error: {result}")
        return 2
    record = {
        "value_id": str(result.value_id),
        "series_key": result.series_key,
        "kind": result.kind,
        "period": result.period,
        "release_period": result.release_period,
        "value": f"{result.value.normalize():f}",
        "unit": result.unit,
        "recorded_at": _utc(result.observed_at),
    }
    _print(
        record,
        args.json,
        [
            f"recorded: {result.kind} {result.series_key} {result.period} = "
            f"{result.value.normalize():f} {result.unit} ({result.value_id}; audited)"
        ],
    )
    return 0


def _cmd_macro_list(args: argparse.Namespace) -> int:
    from trading_platform.news.macro import releases

    as_of, problem = _moment_or_none(args.as_of, "as-of time")
    if problem:
        print(problem)
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            return await releases(session, args.series, as_of)

    found = _with_factory(work)[: max(1, args.limit)]

    def number(point: Any) -> str:
        return "-" if point is None else f"{point.value.normalize():f}"

    rows = [
        {
            "release_period": r.release_period,
            "release_time": _utc(r.release_time),
            "unit": r.actual.unit,
            "actual": number(r.actual),
            "previous": number(r.previous),
            "revised_previous": number(r.revised_previous),
            "consensus": number(r.consensus),
            "surprise": None if r.surprise.value is None else f"{r.surprise.value.normalize():f}",
            "surprise_reason": r.surprise.reason.value if r.surprise.reason else None,
            "standardized": None
            if r.standardized.value is None
            else f"{r.standardized.value.normalize():f}",
            "standardized_reason": r.standardized.reason.value if r.standardized.reason else None,
            "history": r.standardized.history,
        }
        for r in found
    ]
    lines = [
        f"{r['release_period']:<9} released {r['release_time']}  actual {r['actual']}"
        f" (previous {r['previous']}, revised {r['revised_previous']}) {r['unit']}"
        f"  consensus {r['consensus']}  surprise "
        + (r["surprise"] if r["surprise"] is not None else f"none ({r['surprise_reason']})")
        + "  z "
        + (
            r["standardized"]
            if r["standardized"] is not None
            else f"none ({r['standardized_reason']})"
        )
        for r in rows
    ] or [f"no releases of {args.series} are recorded"]
    _print({"series_key": args.series, "releases": rows}, args.json, lines)
    return 0


def _cmd_macro_series(args: argparse.Namespace) -> int:
    from trading_platform.news.macro import series_keys

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            return await series_keys(session)

    keys = _with_factory(work)
    _print({"series": keys}, args.json, keys or ["no macro values are recorded"])
    return 0


# -- discovery -----------------------------------------------------------------------------------
def _query_row(q: Any) -> dict[str, Any]:
    return {
        "query_id": str(q.query_id),
        "class": q.query_class,
        "query": q.query_text,
        "domain": q.domain,
        "timespan": q.timespan,
        "max_records": q.max_records,
        "interval_minutes": q.interval_minutes,
        "origin": q.origin,
        "enabled": q.enabled,
        "note": q.note,
        "disabled_note": q.disabled_note,
    }


def _cmd_discovery_add(args: argparse.Namespace) -> int:
    from trading_platform.core.clock import SystemClock
    from trading_platform.news.discovery import DiscoveryError, add_query, ensure_discovery_source

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            try:
                row = await add_query(
                    session,
                    query_class=args.query_class,
                    terms=args.query,
                    domain=args.domain,
                    timespan=args.timespan,
                    max_records=args.max_records,
                    interval_minutes=args.interval_minutes,
                    origin=args.origin,
                    note=args.note,
                    now=SystemClock().now(),
                )
            except DiscoveryError as exc:
                return str(exc)
            await ensure_discovery_source(session)
            await session.commit()
            return _query_row(row)

    result = _with_factory(work)
    if isinstance(result, str):
        print(f"error: {result}")
        return 2
    _print(
        result,
        args.json,
        [f"registered: {result['query_id']} ({result['class']}: {result['query']!r}; audited)"],
    )
    return 0


def _cmd_discovery_list(args: argparse.Namespace) -> int:
    from trading_platform.news.discovery import list_queries

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            return await list_queries(session)

    rows = [_query_row(q) for q in _with_factory(work)]
    lines = [
        f"{r['query_id']}  {r['class']:<12} {'on ' if r['enabled'] else 'OFF'} {r['query']!r}"
        + (f" @{r['domain']}" if r["domain"] else "")
        + f"  {r['timespan']}, {r['max_records']} max, every {r['interval_minutes']} min"
        + ("  [AI]" if r["origin"] == "AI" else "")
        for r in rows
    ] or ["no discovery queries are registered"]
    _print({"queries": rows}, args.json, lines)
    return 0


def _cmd_discovery_toggle(args: argparse.Namespace) -> int:
    from trading_platform.core.clock import SystemClock
    from trading_platform.news.discovery import DiscoveryError, set_enabled

    query_id, problem = _uuid_or_none(args.query_id, "query")
    if problem or query_id is None:
        print(problem)
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            try:
                row = await set_enabled(
                    session, query_id, enabled=args.enable, note=args.note, now=SystemClock().now()
                )
            except DiscoveryError as exc:
                return str(exc)
            await session.commit()
            return _query_row(row)

    result = _with_factory(work)
    if isinstance(result, str):
        print(f"error: {result}")
        return 2
    _print(result, args.json, [f"{'enabled' if args.enable else 'disabled'}: {result['query_id']}"])
    return 0


def _cmd_discovery_run(args: argparse.Namespace) -> int:
    try:
        config = _load(args)
    except ValueError as exc:
        print(f"error: {exc}")
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        from trading_platform.core.clock import SystemClock
        from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
        from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
        from trading_platform.news.discovery import HOST, run_discovery

        await asyncio.to_thread(root.mkdir, parents=True, exist_ok=True)
        async with HttpDirectoryFetcher(
            allowed_hosts={HOST}, user_agent=config.user_agent, transport=_transport
        ) as fetcher:
            return await run_discovery(
                factory,
                RawArtifactStore(root),
                fetcher,
                clock=SystemClock(),
                force=args.force,
                only_class=args.query_class,
            )

    entries = _with_factory(work)
    rows = [{**_query_row(e.query), **asdict(e.result)} for e in entries]
    lines = [
        f"{e.query.query_class:<12} {e.result.outcome.value:<13} {e.query.query_text!r}  "
        f"{e.result.items_seen} seen, {e.result.items_new} new"
        + (f"  ({e.result.error})" if e.result.error else "")
        for e in entries
    ] or ["nothing is due"]
    _print({"ran": rows}, args.json, lines)
    failed = any(e.result.outcome.value in ("FETCH_FAILED", "PARSE_FAILED") for e in entries)
    return 1 if failed else 0


# -- duplicates ----------------------------------------------------------------------------------
def _cmd_duplicates(args: argparse.Namespace) -> int:
    from datetime import timedelta

    from trading_platform.core.clock import SystemClock
    from trading_platform.news.duplicates import MAX_DOCS, cluster, load_docs

    if args.hours < 1:
        print("error: --hours must be at least 1")
        return 2
    now = SystemClock().now()

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            return await load_docs(session, now - timedelta(hours=args.hours), now, limit=MAX_DOCS)

    docs = _with_factory(work)
    result = cluster(docs)

    def item(d: Any) -> dict[str, Any]:
        return {
            "news_id": d.ref,
            "source": d.source_id,
            "first_observed_at": _utc(d.first_observed_at),
            "title": d.title,
        }

    report: dict[str, Any] = {
        "window_hours": args.hours,
        "compared": len(docs),
        "truncated": len(docs) >= MAX_DOCS,
        "complete": result.complete,
        "groups": [[item(d) for d in group] for group in result.groups],
    }
    lines = [
        f"compared {len(docs)} item(s) first seen in the last {args.hours} hour(s):"
        f" {len(result.groups)} group(s) of certain duplicates, {len(result.possible)} doubtful"
        " pair(s)" + ("" if args.possible else " (--possible lists them)")
    ]
    if report["truncated"]:
        lines.append(f"only the newest {MAX_DOCS} items were compared")
    if not result.complete:
        lines.append(
            "so many headlines look alike that the search stopped early: the groups shown are"
            " real, but there may be others (try a shorter --hours)"
        )
    for number, group in enumerate(result.groups, start=1):
        sources = {d.source_id for d in group}
        lines.append(f"group {number}: {len(group)} items from {len(sources)} source(s)")
        lines += [
            f"  {d.first_observed_at:%Y-%m-%d %H:%M}  {d.source_id}  {d.title}" for d in group
        ]
    if args.possible:
        report["possible"] = [
            {
                "a": item(a),
                "b": item(b),
                "similarity": round(score.similarity, 3),
                "why": list(score.reasons),
            }
            for a, b, score in result.possible
        ]
        for a, b, score in result.possible:
            lines += [
                f"possible ({score.similarity:.2f}; {'; '.join(score.reasons)}):",
                f"  {a.source_id}  {a.title}",
                f"  {b.source_id}  {b.title}",
            ]
    _print(report, args.json, lines)
    return 0


# -- evidence ------------------------------------------------------------------------------------
def _cmd_evidence(args: argparse.Namespace) -> int:
    from trading_platform.core.clock import SystemClock
    from trading_platform.news.evidence import build_evidence, render_for_model
    from trading_platform.news.models import MarketEvent

    event_id, problem = _uuid_or_none(args.event_id, "event")
    as_of, as_of_problem = _moment_or_none(args.as_of, "as-of time")
    if problem or as_of_problem:
        print(problem or as_of_problem)
        return 2
    decision = as_of or SystemClock().now()

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> Any:
        async with factory() as session:
            event = await session.get(MarketEvent, event_id)
            if event is None or event.first_public_observed_at > decision:
                return None
            return await build_evidence(session, [event], decision)

    package = _with_factory(work)
    if package is None:
        print("error: no such event, or it was not yet known at that time")
        return 2
    if args.prompt:
        print(render_for_model(package))
    else:
        print(json.dumps(package.model_dump(mode="json"), indent=2, sort_keys=True))
    return 0
