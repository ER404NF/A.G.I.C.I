"""``trading-platform fundamentals ...`` (M8.11, M8.77, M8.95): operate the filings store.

* ``import-bulk``: load issuers from SEC ``submissions.zip`` / ``companyfacts.zip`` files already on
  disk. Offline: nothing is fetched. Archive limits are flags (M8.93), rejections are shown.
* ``normalize``: run the normalizer for one issuer or all of them. Safe to repeat: normalized facts
  are immutable and supersession is recomputed, so a second run changes nothing (M8.77).
* ``review``: what the normalizer could not decide for an issuer (M8.78), biggest first; read-only.
* ``events``: (re)build the timeline events of stored filings. Filings ingested from now on get
  theirs automatically; this covers issuers loaded before that, and is safe to repeat.
* ``status``: the storage and health counts M8.95 asks for, plus anything that failed to parse.

Output is plain text, or JSON with ``--json``. Exit status is 1 when something needs attention
(a CIK that did not import cleanly, a failed parse), so the commands compose in scripts.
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

RAW_SUBPATH = ("raw", "sec")  # data/raw/<provider>/ (M0.31)
BACKFILL_NOTE = (
    "note: imported filings count as first observed now, so history is knowable only from today "
    "(M8.31); latest-known reads are complete, past-date point-in-time reads are not."
)


def register(subparsers: Any) -> None:
    group = subparsers.add_parser(
        "fundamentals", help="Filings and fundamentals store: bulk import, normalize, status."
    )
    group.add_argument("--json", action="store_true", help="Machine-readable output.")
    commands = group.add_subparsers(dest="fundamentals_command", required=True)

    bulk = commands.add_parser(
        "import-bulk", help="Import issuers from SEC bulk ZIPs on disk (no network)."
    )
    bulk.add_argument("--submissions-zip", type=Path, default=None)
    bulk.add_argument("--companyfacts-zip", type=Path, default=None)
    bulk.add_argument(
        "--cik",
        action="append",
        default=None,
        help="Import only this CIK (repeatable). Default: every CIK the archives hold.",
    )
    bulk.add_argument("--max-member-mb", type=int, default=None, help="Cap per file (default 100).")
    bulk.add_argument(
        "--max-total-gb", type=float, default=None, help="Cap for the whole run (default 8)."
    )
    bulk.add_argument(
        "--max-ratio", type=int, default=None, help="Refuse files that inflate more than this."
    )
    bulk.set_defaults(func=_cmd_import_bulk)

    normalize = commands.add_parser(
        "normalize", help="Normalize stored facts into canonical metrics."
    )
    which = normalize.add_mutually_exclusive_group(required=True)
    which.add_argument("--cik", help="One issuer, by SEC CIK.")
    which.add_argument("--all", action="store_true", help="Every issuer that has an SEC CIK.")
    normalize.set_defaults(func=_cmd_normalize)

    review = commands.add_parser(
        "review", help="List what the normalizer could not decide (read-only)."
    )
    which_review = review.add_mutually_exclusive_group(required=True)
    which_review.add_argument("--cik", help="One issuer, by SEC CIK.")
    which_review.add_argument(
        "--all", action="store_true", help="Every issuer that has an SEC CIK."
    )
    review.add_argument(
        "--top", type=int, default=20, help="Most items shown per kind and issuer (default 20)."
    )
    review.set_defaults(func=_cmd_review)

    events = commands.add_parser("events", help="Build the timeline events of stored filings.")
    which_events = events.add_mutually_exclusive_group(required=True)
    which_events.add_argument("--cik", help="One issuer, by SEC CIK.")
    which_events.add_argument(
        "--all", action="store_true", help="Every issuer that has an SEC CIK."
    )
    events.set_defaults(func=_cmd_events)

    doctor = commands.add_parser("doctor", help="One PASS/WARN/FAIL line per capability.")
    doctor.set_defaults(func=_cmd_doctor)

    status = commands.add_parser("status", help="Counts, bytes by source and failed parses.")
    status.set_defaults(func=_cmd_status)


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


def _print(report: dict[str, Any], as_json: bool, lines: list[str]) -> None:
    print(
        json.dumps(report, indent=2, sort_keys=True, default=str) if as_json else "\n".join(lines)
    )


# -- import-bulk -------------------------------------------------------------------------------
def _limits(args: argparse.Namespace) -> Any:
    from trading_platform.fundamentals.ingestion.archive import ArchiveLimits

    defaults = ArchiveLimits()
    return ArchiveLimits(
        max_member_bytes=defaults.max_member_bytes
        if args.max_member_mb is None
        else int(args.max_member_mb * 1024 * 1024),
        max_total_bytes=defaults.max_total_bytes
        if args.max_total_gb is None
        else int(args.max_total_gb * 1024 * 1024 * 1024),
        max_ratio=defaults.max_ratio if args.max_ratio is None else args.max_ratio,
    )


def _cmd_import_bulk(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime

    from trading_platform.fundamentals.ingestion.archive import ArchiveRejected
    from trading_platform.fundamentals.ingestion.bulk import import_bulk
    from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore

    if args.submissions_zip is None and args.companyfacts_zip is None:
        print("error: give --submissions-zip and/or --companyfacts-zip")
        return 2
    try:
        limits = _limits(args)
    except ValueError as exc:
        print(f"error: {exc}")
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> Any:
        await asyncio.to_thread(root.mkdir, parents=True, exist_ok=True)
        return await import_bulk(
            factory,
            RawArtifactStore(root),
            submissions_zip=args.submissions_zip,
            companyfacts_zip=args.companyfacts_zip,
            retrieved_at=datetime.now(UTC),
            ciks=args.cik,
            limits=limits,
        )

    try:
        report = _with_factory(work)
    except (ArchiveRejected, ValueError) as exc:
        print(f"error: {exc}")
        return 2

    failed = [o for o in report.outcomes if o.errors]
    payload = {
        "issuers": [asdict(o) for o in report.outcomes],
        "rejections": [
            {"archive": a, "member": m, "reason": r, "detail": d}
            for a, m, r, d in report.rejections
        ],
        "bytes_read": report.bytes_read,
        "ignored_members": report.ignored_members,
        "note": BACKFILL_NOTE,
    }
    lines = [
        f"{o.cik}: filings +{o.filings_inserted} ~{o.filings_updated} ={o.filings_unchanged}, "
        f"history files {o.shards_imported}, facts +{o.facts_inserted}/{o.facts_seen}"
        + (f"  [{len(o.errors)} problem(s)]" if o.errors else "")
        for o in report.outcomes
    ]
    for o in failed:
        lines += [f"  ! {o.cik}: {e}" for e in o.errors]
    lines += [f"  refused {a}/{m!r}: {r}" for a, m, r, _ in report.rejections]
    lines += [
        f"{len(report.outcomes)} issuer(s), {report.bytes_read} bytes read, "
        f"{report.ignored_members} non-SEC member(s) ignored",
        BACKFILL_NOTE,
    ]
    _print(payload, args.json, lines)
    return 1 if failed else 0


# -- normalize ---------------------------------------------------------------------------------
def _cmd_normalize(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime

    from sqlalchemy import select

    from trading_platform.fundamentals.domain.filings import FilingIdentityError, normalize_cik
    from trading_platform.fundamentals.normalization.service import normalize_issuer
    from trading_platform.instruments.enums import IssuerIdentifierType
    from trading_platform.instruments.models import IssuerIdentifier

    try:
        wanted = None if args.all else normalize_cik(args.cik)
    except FilingIdentityError as exc:
        print(f"error: {exc}")
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        async with factory() as session:
            query = select(IssuerIdentifier.id_value, IssuerIdentifier.issuer_id).where(
                IssuerIdentifier.id_type == IssuerIdentifierType.SEC_CIK.value
            )
            if wanted is not None:
                query = query.where(IssuerIdentifier.id_value == wanted)
            for cik, issuer_id in await session.execute(query.order_by(IssuerIdentifier.id_value)):
                result = await normalize_issuer(session, issuer_id, now=datetime.now(UTC))
                out.append(
                    {
                        "cik": cik,
                        "facts_inserted": result.facts_inserted,
                        "facts_total": result.facts_total,
                        "superseded": result.superseded,
                        "excluded": result.excluded,
                        "unanchored": result.unanchored,
                        "missing_prior": result.missing_prior,
                    }
                )
            await session.commit()
        return out

    results = _with_factory(work)
    if not results:
        print(f"error: no issuer with SEC CIK {wanted}" if wanted else "no SEC issuers found")
        return 1 if wanted else 0
    lines = [
        f"{r['cik']}: +{r['facts_inserted']} normalized ({r['facts_total']} total), "
        f"{r['superseded']} superseded, {r['unanchored']} without a known filing time, "
        f"excluded {r['excluded'] or 'none'}"
        for r in results
    ]
    _print({"issuers": results}, args.json, lines)
    return 0


# -- review ------------------------------------------------------------------------------------
def _cmd_review(args: argparse.Namespace) -> int:
    from sqlalchemy import select

    from trading_platform.fundamentals.domain.filings import FilingIdentityError, normalize_cik
    from trading_platform.fundamentals.normalization.review import ReviewKind
    from trading_platform.fundamentals.normalization.service import review_issuer
    from trading_platform.instruments.enums import IssuerIdentifierType
    from trading_platform.instruments.models import IssuerIdentifier

    if args.top < 1:
        print("error: --top must be at least 1")
        return 2
    try:
        wanted = None if args.all else normalize_cik(args.cik)
    except FilingIdentityError as exc:
        print(f"error: {exc}")
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        async with factory() as session:
            query = select(IssuerIdentifier.id_value, IssuerIdentifier.issuer_id).where(
                IssuerIdentifier.id_type == IssuerIdentifierType.SEC_CIK.value
            )
            if wanted is not None:
                query = query.where(IssuerIdentifier.id_value == wanted)
            for cik, issuer_id in await session.execute(query.order_by(IssuerIdentifier.id_value)):
                items = await review_issuer(session, issuer_id)
                totals = {
                    kind.value: sum(1 for i in items if i.kind is kind) for kind in ReviewKind
                }
                shown: list[dict[str, Any]] = []
                per_kind: dict[str, int] = {}
                for item in items:  # already biggest first within each kind
                    per_kind[item.kind.value] = per_kind.get(item.kind.value, 0) + 1
                    if per_kind[item.kind.value] <= args.top:
                        shown.append(asdict(item))
                out.append({"cik": cik, "totals": totals, "items": shown})
        return out

    results = _with_factory(work)
    if not results:
        print(f"error: no issuer with SEC CIK {wanted}" if wanted else "no SEC issuers found")
        return 1 if wanted else 0
    lines: list[str] = []
    for result in results:
        counted = ", ".join(f"{k} {v}" for k, v in result["totals"].items() if v) or "nothing"
        lines.append(f"{result['cik']}: {counted}")
        for item in result["items"]:
            where = f" ({item['unit']})" if item["unit"] else ""
            label = f" - {item['label']}" if item["label"] else ""
            lines.append(
                f"  {item['kind']}  {item['subject']}{where} x{item['count']}{label}"
                f"  e.g. {'; '.join(item['examples'])}"
            )
    _print({"issuers": results}, args.json, lines)
    return 0


# -- events ------------------------------------------------------------------------------------
def _cmd_events(args: argparse.Namespace) -> int:
    from sqlalchemy import select

    from trading_platform.fundamentals.domain.filings import FilingIdentityError, normalize_cik
    from trading_platform.fundamentals.events import sync_filing_events
    from trading_platform.instruments.enums import IssuerIdentifierType
    from trading_platform.instruments.models import IssuerIdentifier

    try:
        wanted = None if args.all else normalize_cik(args.cik)
    except FilingIdentityError as exc:
        print(f"error: {exc}")
        return 2

    async def work(factory: async_sessionmaker[AsyncSession], _root: Path) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        async with factory() as session:
            query = select(IssuerIdentifier.id_value, IssuerIdentifier.issuer_id).where(
                IssuerIdentifier.id_type == IssuerIdentifierType.SEC_CIK.value
            )
            if wanted is not None:
                query = query.where(IssuerIdentifier.id_value == wanted)
            for cik, issuer_id in await session.execute(query.order_by(IssuerIdentifier.id_value)):
                result = await sync_filing_events(session, issuer_id)
                out.append(
                    {
                        "cik": cik,
                        "created": result.created,
                        "updated": result.updated,
                        "unchanged": result.unchanged,
                    }
                )
            await session.commit()
        return out

    results = _with_factory(work)
    if not results:
        print(f"error: no issuer with SEC CIK {wanted}" if wanted else "no SEC issuers found")
        return 1 if wanted else 0
    lines = [
        f"{r['cik']}: {r['created']} created, {r['updated']} updated, {r['unchanged']} unchanged"
        for r in results
    ]
    _print({"issuers": results}, args.json, lines)
    return 0


# -- status ------------------------------------------------------------------------------------
def _cmd_status(args: argparse.Namespace) -> int:
    from datetime import UTC

    from sqlalchemy import func, select

    from trading_platform.fundamentals.models import (
        NormalizationRunRow,
        NormalizedFinancialFactRow,
        RawArtifactRow,
        RawFinancialFactRow,
        RegulatoryFiling,
    )
    from trading_platform.fundamentals.quality import data_quality
    from trading_platform.instruments.enums import IssuerIdentifierType
    from trading_platform.instruments.models import IssuerIdentifier

    async def work(factory: async_sessionmaker[AsyncSession], root: Path) -> dict[str, Any]:
        async with factory() as session:

            async def count(model: Any, *where: Any) -> int:
                query = select(func.count()).select_from(model)
                if where:
                    query = query.where(*where)
                return int((await session.execute(query)).scalar_one())

            by_source = {
                source: int(total)
                for source, total in (
                    await session.execute(
                        select(
                            RawArtifactRow.source,
                            func.coalesce(func.sum(RawArtifactRow.byte_length), 0),
                        )
                        .group_by(RawArtifactRow.source)
                        .order_by(RawArtifactRow.source)
                    )
                )
            }
            failed = [
                {"source_url": url, "error": error}
                for url, error in (
                    await session.execute(
                        select(RawArtifactRow.source_url, RawArtifactRow.parser_error)
                        .where(RawArtifactRow.parser_status == "FAILED")
                        .order_by(RawArtifactRow.retrieved_at.desc())
                        .limit(20)
                    )
                )
            ]
            last_run = (
                await session.execute(
                    select(NormalizationRunRow.started_at, NormalizationRunRow.mapping_version)
                    .order_by(NormalizationRunRow.started_at.desc())
                    .limit(1)
                )
            ).first()
            quality = await data_quality(session)
            return {
                "quality": quality,
                "issuer_count": await count(
                    IssuerIdentifier,
                    IssuerIdentifier.id_type == IssuerIdentifierType.SEC_CIK.value,
                ),
                "filing_count": await count(RegulatoryFiling),
                "raw_artifact_count": await count(RawArtifactRow),
                "raw_bytes_by_source": by_source,
                "raw_fact_count": await count(RawFinancialFactRow),
                "normalized_fact_count": await count(NormalizedFinancialFactRow),
                "failed_artifacts": failed,
                "last_normalization": None
                if last_run is None
                else {
                    "started_at": last_run[0].astimezone(UTC).isoformat(),
                    "mapping_version": last_run[1],
                },
                "raw_store": str(root),
            }

    report = _with_factory(work)
    lines = [
        f"issuers: {report['issuer_count']}   filings: {report['filing_count']}",
        f"raw artifacts: {report['raw_artifact_count']}   "
        f"bytes by source: {report['raw_bytes_by_source'] or 'none'}",
        f"raw facts: {report['raw_fact_count']}   "
        f"normalized facts: {report['normalized_fact_count']}",
        f"last normalization: {report['last_normalization'] or 'never'}",
        f"raw store: {report['raw_store']}",
    ]
    for source, figures in report["quality"]["sources"].items():
        lines.append(f"{source}: " + ", ".join(f"{k}={v}" for k, v in figures.items()))
    lines.append(
        f"excluded from normalization: {report['quality']['excluded_from_normalization'] or 'none'}"
        f"   mapping versions: {report['quality']['mapping_versions'] or 'none'}"
    )
    lines += [f"FAILED PARSE: {f['source_url']}: {f['error']}" for f in report["failed_artifacts"]]
    _print(report, args.json, lines)
    return 1 if report["failed_artifacts"] else 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    from trading_platform.fundamentals.doctor import exit_code, run_doctor

    checks = run_doctor()
    for check in checks:
        print(f"[{check.state.value}] {check.name}: {check.detail}")
    return exit_code(checks)
