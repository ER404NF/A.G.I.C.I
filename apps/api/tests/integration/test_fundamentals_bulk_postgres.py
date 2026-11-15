"""Importing SEC bulk ZIPs from disk on real PostgreSQL (M8.11, M8.93, M8.106 #104-106).

Two issuers: Contoso (submissions with an extra history file, and company facts) and Fabrikam (a
corrupt company-facts file). The archives also hold a name that tries to climb out of the directory
and a file that is not an SEC file at all.
"""

from __future__ import annotations

import asyncio
import json
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import delete, func, select

from tests.integration.conftest import Factory
from trading_platform import cli as root_cli
from trading_platform.fundamentals import cli as fundamentals_cli
from trading_platform.fundamentals.ingestion.archive import ArchiveLimits, ArchiveRejected
from trading_platform.fundamentals.ingestion.bulk import import_bulk
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.fundamentals.models import (
    CompanyEventRow,
    NormalizationRunRow,
    NormalizedFinancialFactRow,
    RawArtifactRow,
    RawFinancialFactRow,
    RegulatoryFiling,
)
from trading_platform.fundamentals.normalization.pointintime import QueryMode
from trading_platform.fundamentals.normalization.service import normalize_issuer
from trading_platform.fundamentals.queries import metric_points
from trading_platform.instruments.enums import IssuerIdentifierType
from trading_platform.instruments.models import Issuer, IssuerIdentifier

CONTOSO, FABRIKAM = "0000789019", "0001111111"
RETRIEVED = datetime(2027, 3, 1, 12, 0, tzinfo=UTC)
RECENT_Q = "0000789019-26-000005"  # 10-Q accepted 2026-05-05
RECENT_K = "0000789019-26-000004"  # 10-K accepted 2026-02-20
OLD_K = "0000789019-20-000001"  # 10-K for 2019, accepted 2020-02-20 and only in the history file


def arrays(rows: list[tuple[str, str, str, str]]) -> dict[str, list[str]]:
    """rows are (accession, form, filed date, acceptance time)."""

    return {
        "accessionNumber": [r[0] for r in rows],
        "form": [r[1] for r in rows],
        "filingDate": [r[2] for r in rows],
        "acceptanceDateTime": [r[3] for r in rows],
        "primaryDocument": [f"{r[0]}.htm" for r in rows],
    }


def submissions(cik: str, name: str, rows, shard: str | None = None) -> bytes:  # type: ignore[no-untyped-def]
    filings: dict[str, object] = {"recent": arrays(rows)}
    if shard:
        filings["files"] = [
            {"name": shard, "filingFrom": "2020-01-01", "filingTo": "2020-12-31", "filingCount": 1}
        ]
    return json.dumps({"cik": cik, "name": name, "filings": filings}).encode()


def fact(accn: str, form: str, filed: str, start: str, end: str, val: int) -> dict:  # type: ignore[type-arg]
    return {"start": start, "end": end, "val": val, "accn": accn, "form": form, "filed": filed}


def companyfacts(cik: str, entries: list[dict]) -> bytes:  # type: ignore[type-arg]
    return json.dumps(
        {
            "cik": int(cik),
            "entityName": "Contoso Ltd.",
            "facts": {"us-gaap": {"Revenues": {"label": "Revenues", "units": {"USD": entries}}}},
        }
    ).encode()


def write_zip(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(zipfile.ZipInfo(name), data)
    return path


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


@pytest.fixture
def archives(tmp_path: Path) -> tuple[Path, Path]:
    shard = f"CIK{CONTOSO}-submissions-001.json"
    sub = write_zip(
        tmp_path / "submissions.zip",
        {
            f"CIK{CONTOSO}.json": submissions(
                CONTOSO,
                "Contoso Ltd.",
                [
                    (RECENT_K, "10-K", "2026-02-20", "2026-02-20T21:00:00.000Z"),
                    (RECENT_Q, "10-Q", "2026-05-05", "2026-05-05T20:00:00.000Z"),
                ],
                shard=shard,
            ),
            shard: json.dumps(
                arrays([(OLD_K, "10-K", "2020-02-20", "2020-02-20T21:00:00.000Z")])
            ).encode(),
            f"CIK{FABRIKAM}.json": submissions(
                FABRIKAM,
                "Fabrikam Inc.",
                [("0001111111-26-000001", "10-Q", "2026-05-06", "2026-05-06T20:00:00.000Z")],
            ),
            "../evil.json": b"{}",
            "notes.txt": b"not an SEC file",
        },
    )
    facts = write_zip(
        tmp_path / "companyfacts.zip",
        {
            f"CIK{CONTOSO}.json": companyfacts(
                CONTOSO,
                [
                    fact(OLD_K, "10-K", "2020-02-20", "2019-01-01", "2019-12-31", 400),
                    fact(RECENT_Q, "10-Q", "2026-05-05", "2026-01-01", "2026-03-31", 140),
                ],
            ),
            f"CIK{FABRIKAM}.json": b"{ this is not json",
        },
    )
    return sub, facts


async def test_two_issuers_import_and_a_bad_member_only_fails_its_own_issuer(
    factory: Factory, store: RawArtifactStore, archives: tuple[Path, Path]
) -> None:
    sub, facts = archives
    report = await import_bulk(
        factory, store, submissions_zip=sub, companyfacts_zip=facts, retrieved_at=RETRIEVED
    )
    by_cik = {o.cik: o for o in report.outcomes}
    assert sorted(by_cik) == [CONTOSO, FABRIKAM]

    contoso = by_cik[CONTOSO]
    assert contoso.errors == []
    assert (contoso.filings_inserted, contoso.shards_imported) == (3, 1)  # 2 recent + 1 history
    assert contoso.facts_seen == 2 and contoso.facts_inserted == 2

    fabrikam = by_cik[FABRIKAM]
    assert fabrikam.filings_inserted == 1  # its submissions were fine
    assert len(fabrikam.errors) == 1 and "companyfacts.zip" in fabrikam.errors[0]
    assert report.bytes_read > 0 and report.ignored_members == 1  # notes.txt: not an SEC file

    # the traversal name was refused and named in the report; nothing was extracted
    refused = [(a, m, r) for a, m, r, _ in report.rejections]
    assert ("submissions.zip", "../evil.json", "UNSAFE_NAME") in refused

    async with factory() as session:
        filings = (await session.execute(select(RegulatoryFiling))).scalars().all()
        artifacts = (await session.execute(select(RawArtifactRow))).scalars().all()
        names = {n for (n,) in (await session.execute(select(Issuer.legal_name))).all()}
        ciks = {
            v
            for (v,) in (
                await session.execute(
                    select(IssuerIdentifier.id_value).where(
                        IssuerIdentifier.id_type == IssuerIdentifierType.SEC_CIK.value
                    )
                )
            ).all()
        }
        unlinked = (
            await session.execute(
                select(func.count())
                .select_from(RawFinancialFactRow)
                .where(RawFinancialFactRow.filing_id.is_(None))
            )
        ).scalar_one()
    assert {f.source_filing_id for f in filings} == {
        OLD_K,
        RECENT_K,
        RECENT_Q,
        "0001111111-26-000001",
    }
    assert names == {"Contoso Ltd.", "Fabrikam Inc."} and ciks == {CONTOSO, FABRIKAM}
    assert unlinked == 0  # every fact found its filing, including the one from the history file
    assert all(a.source_url.startswith("bulk-archive:") for a in artifacts)
    statuses = {(a.source_url.rsplit("/", 1)[-1], a.parser_status) for a in artifacts}
    assert (f"CIK{FABRIKAM}.json", "FAILED") in statuses  # kept, marked, reprocessable
    assert (f"CIK{CONTOSO}-submissions-001.json", "PARSED") in statuses


async def test_importing_again_changes_nothing_but_the_record_of_the_fetch(
    factory: Factory, store: RawArtifactStore, archives: tuple[Path, Path]
) -> None:
    sub, facts = archives
    await import_bulk(
        factory, store, submissions_zip=sub, companyfacts_zip=facts, retrieved_at=RETRIEVED
    )

    async def counts() -> tuple[list[int], int]:
        async with factory() as session:
            rows = [
                (await session.execute(select(func.count()).select_from(t))).scalar_one()
                for t in (RegulatoryFiling, RawFinancialFactRow, RawArtifactRow)
            ]
            distinct_bytes = (
                await session.execute(select(func.count(func.distinct(RawArtifactRow.sha256))))
            ).scalar_one()
        return rows, distinct_bytes

    (filings, fact_rows, fetches), distinct = await counts()
    again = await import_bulk(
        factory,
        store,
        submissions_zip=sub,
        companyfacts_zip=facts,
        retrieved_at=RETRIEVED.replace(hour=13),
        ciks=[CONTOSO],
    )
    contoso = again.outcomes[0]
    assert (contoso.filings_inserted, contoso.facts_inserted) == (0, 0)
    assert contoso.filings_unchanged == 3
    (filings2, fact_rows2, fetches2), distinct2 = await counts()
    assert (filings2, fact_rows2) == (filings, fact_rows)  # no filing or fact was added
    assert fetches2 == fetches + 3  # main file, history file, company facts: three new fetches
    assert distinct2 == distinct  # ...of bytes already held: the content is stored once


async def test_only_the_requested_issuers_are_imported(
    factory: Factory, store: RawArtifactStore, archives: tuple[Path, Path]
) -> None:
    sub, facts = archives
    report = await import_bulk(
        factory,
        store,
        submissions_zip=sub,
        companyfacts_zip=facts,
        retrieved_at=RETRIEVED,
        ciks=["789019", "9999999"],  # an unpadded CIK is the same CIK; the second is in no archive
    )
    by_cik = {o.cik: o for o in report.outcomes}
    assert sorted(by_cik) == [CONTOSO, "0009999999"]
    assert by_cik[CONTOSO].errors == []
    assert len(by_cik["0009999999"].errors) == 2  # no submissions file, no company facts
    async with factory() as session:
        count = (await session.execute(select(func.count()).select_from(Issuer))).scalar_one()
    assert count == 1  # Fabrikam was not asked for and is not there


async def test_a_limit_breach_is_reported_per_issuer_not_raised(
    factory: Factory, store: RawArtifactStore, archives: tuple[Path, Path]
) -> None:
    sub, facts = archives
    report = await import_bulk(
        factory,
        store,
        submissions_zip=sub,
        companyfacts_zip=facts,
        retrieved_at=RETRIEVED,
        limits=ArchiveLimits(max_member_bytes=50),  # smaller than any real file
    )
    assert all(o.errors and o.filings_inserted == 0 for o in report.outcomes)
    assert {r for _, _, r, _ in report.rejections} >= {"TOO_LARGE", "UNSAFE_NAME"}
    async with factory() as session:
        assert (await session.execute(select(func.count()).select_from(Issuer))).scalar_one() == 0


async def test_an_archive_that_is_not_a_zip_stops_the_import(
    factory: Factory, store: RawArtifactStore, tmp_path: Path
) -> None:
    fake = tmp_path / "submissions.zip"
    fake.write_bytes(b"definitely not a zip")
    with pytest.raises(ArchiveRejected):
        await import_bulk(
            factory, store, submissions_zip=fake, companyfacts_zip=None, retrieved_at=RETRIEVED
        )
    with pytest.raises(ValueError, match="at least one archive"):
        await import_bulk(
            factory, store, submissions_zip=None, companyfacts_zip=None, retrieved_at=RETRIEVED
        )
    with pytest.raises(ValueError, match="timezone"):
        await import_bulk(
            factory,
            store,
            submissions_zip=fake,
            companyfacts_zip=None,
            retrieved_at=datetime(2027, 3, 1),
        )


async def test_backfilled_history_is_known_only_from_the_import_the_documented_limit(
    factory: Factory, store: RawArtifactStore, archives: tuple[Path, Path]
) -> None:
    """Every filing in an archive is first observed NOW, so under the conservative rule
    (max of accepted and first observed) a read as of a past date finds nothing for it. This pins
    the limit down so nobody mistakes imported history for point-in-time-safe history."""

    sub, facts = archives
    await import_bulk(
        factory,
        store,
        submissions_zip=sub,
        companyfacts_zip=facts,
        retrieved_at=RETRIEVED,
        ciks=[CONTOSO],
    )
    async with factory() as session:
        issuer_id = (
            await session.execute(
                select(IssuerIdentifier.issuer_id).where(IssuerIdentifier.id_value == CONTOSO)
            )
        ).scalar_one()
        filings = (await session.execute(select(RegulatoryFiling))).scalars().all()
        await normalize_issuer(session, issuer_id, now=RETRIEVED)
        await session.commit()
        stored = (
            (await session.execute(select(NormalizedFinancialFactRow.knowledge_start)))
            .scalars()
            .all()
        )
        long_after_acceptance = datetime(2026, 6, 1, tzinfo=UTC)  # the 10-Q was accepted 2026-05-05
        as_of_then = await metric_points(
            session,
            issuer_id,
            mode=QueryMode.AS_FILED_AT,
            as_of=long_after_acceptance,
            metric="revenue",
        )
        latest = await metric_points(
            session, issuer_id, mode=QueryMode.LATEST_KNOWN, metric="revenue"
        )
    assert {f.first_observed_at for f in filings} == {RETRIEVED}  # even the 2020 filing
    assert {f.filed_date for f in filings} >= {date(2020, 2, 20), date(2026, 5, 5)}
    assert set(stored) == {RETRIEVED}
    assert as_of_then == []  # not knowable on 2026-06-01: we only saw it in 2027
    assert sorted(str(p.fact.value) for p in latest) == ["140", "400"]  # the latest view is whole


# -- the command line ---------------------------------------------------------------------------
async def run_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    factory: Factory,
    root: Path,
    *argv: str,
) -> tuple[int, str]:
    """Run the real parser and command end to end. The command's database work is scheduled on this
    test's own event loop (and its throwaway schema) while the command itself runs in a thread, so
    everything after the database call, the formatting and the exit status, runs too."""

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        fundamentals_cli,
        "_with_factory",
        lambda work: asyncio.run_coroutine_threadsafe(work(factory, root), loop).result(),
    )
    args = root_cli.build_parser().parse_args(["fundamentals", *argv])
    code = await asyncio.to_thread(args.func, args)
    return code, capsys.readouterr().out


async def test_the_import_command_reports_every_issuer_and_exits_1_if_one_failed(
    factory: Factory,
    archives: tuple[Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sub, facts = archives
    code, out = await run_cli(
        monkeypatch,
        capsys,
        factory,
        tmp_path / "rawstore",
        "import-bulk",
        "--submissions-zip",
        str(sub),
        "--companyfacts-zip",
        str(facts),
    )
    assert code == 1  # Fabrikam's company facts did not parse
    assert f"{CONTOSO}: filings +3" in out and "history files 1" in out and "facts +2/2" in out
    assert f"{FABRIKAM}:" in out and "1 problem(s)" in out
    assert "refused submissions.zip/'../evil.json': UNSAFE_NAME" in out
    assert "first observed now" in out  # the backfill limit is stated on every run
    assert (tmp_path / "rawstore").is_dir()  # the raw store was created where it was pointed


async def test_the_import_command_can_be_limited_to_one_issuer_and_speaks_json(
    factory: Factory,
    archives: tuple[Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sub, facts = archives
    code, out = await run_cli(
        monkeypatch,
        capsys,
        factory,
        tmp_path / "raw",
        "--json",
        "import-bulk",
        "--submissions-zip",
        str(sub),
        "--companyfacts-zip",
        str(facts),
        "--cik",
        "789019",
    )
    payload = json.loads(out)
    assert code == 0
    assert [i["cik"] for i in payload["issuers"]] == [CONTOSO]
    assert payload["issuers"][0]["facts_inserted"] == 2 and payload["issuers"][0]["errors"] == []
    assert payload["rejections"][0]["reason"] == "UNSAFE_NAME"
    assert payload["bytes_read"] > 0 and "first observed now" in payload["note"]


async def test_the_import_command_refuses_unusable_input_with_status_2(
    factory: Factory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = tmp_path / "submissions.zip"
    fake.write_bytes(b"not a zip")
    for argv in (
        ("import-bulk",),
        ("import-bulk", "--submissions-zip", str(fake)),
        ("import-bulk", "--submissions-zip", str(fake), "--max-ratio", "0"),
    ):
        code, out = await run_cli(monkeypatch, capsys, factory, tmp_path / "raw", *argv)
        assert code == 2 and out.startswith("error:"), argv


async def test_normalize_and_status_report_what_is_there(
    factory: Factory,
    archives: tuple[Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sub, facts = archives
    root = tmp_path / "raw"
    await run_cli(
        monkeypatch,
        capsys,
        factory,
        root,
        "import-bulk",
        "--submissions-zip",
        str(sub),
        "--companyfacts-zip",
        str(facts),
        "--cik",
        CONTOSO,
    )
    nothing_yet = await run_cli(monkeypatch, capsys, factory, root, "--json", "status")
    assert nothing_yet[0] == 0
    before = json.loads(nothing_yet[1])
    assert (before["issuer_count"], before["filing_count"]) == (1, 3)
    assert before["raw_fact_count"] == 2 and before["normalized_fact_count"] == 0
    assert before["last_normalization"] is None and before["failed_artifacts"] == []
    assert before["raw_bytes_by_source"]["SEC"] > 0  # M8.95: raw bytes by source

    code, out = await run_cli(monkeypatch, capsys, factory, root, "normalize", "--cik", "789019")
    assert code == 0 and f"{CONTOSO}: +2 normalized" in out
    again = await run_cli(monkeypatch, capsys, factory, root, "--json", "normalize", "--all")
    [result] = json.loads(again[1])["issuers"]
    assert result["facts_inserted"] == 0 and result["facts_total"] == 2  # a rerun adds nothing

    after = json.loads((await run_cli(monkeypatch, capsys, factory, root, "--json", "status"))[1])
    assert after["normalized_fact_count"] == 2
    assert after["last_normalization"]["mapping_version"] == "us-gaap-map-v1"


async def test_status_flags_a_failed_parse_and_normalize_rejects_a_bad_cik(
    factory: Factory,
    archives: tuple[Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sub, facts = archives
    root = tmp_path / "raw"
    await run_cli(
        monkeypatch,
        capsys,
        factory,
        root,
        "import-bulk",
        "--submissions-zip",
        str(sub),
        "--companyfacts-zip",
        str(facts),
    )
    code, out = await run_cli(monkeypatch, capsys, factory, root, "status")
    assert code == 1  # something needs attention, so scripts can notice
    assert f"FAILED PARSE: bulk-archive:companyfacts.zip/CIK{FABRIKAM}.json" in out
    assert (await run_cli(monkeypatch, capsys, factory, root, "normalize", "--cik", "abc"))[0] == 2
    assert (await run_cli(monkeypatch, capsys, factory, root, "events", "--cik", "abc"))[0] == 2
    missing = await run_cli(monkeypatch, capsys, factory, root, "normalize", "--cik", "555")
    assert missing[0] == 1 and "no issuer with SEC CIK 0000000555" in missing[1]


async def test_importing_filings_puts_them_on_the_timeline_and_the_command_can_rebuild_it(
    factory: Factory,
    archives: tuple[Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sub_zip, facts_zip = archives
    root = tmp_path / "raw"
    await import_bulk(
        factory,
        RawArtifactStore(root),
        submissions_zip=sub_zip,
        companyfacts_zip=facts_zip,
        retrieved_at=RETRIEVED,
        ciks=[CONTOSO],
    )
    async with factory() as session:
        events = (await session.execute(select(CompanyEventRow))).scalars().all()
        assert {e.source_event_id for e in events} == {
            OLD_K,
            RECENT_K,
            RECENT_Q,
        }  # incl. history file
        assert {e.observed_at for e in events} == {RETRIEVED}
        await session.execute(delete(CompanyEventRow))  # as if loaded before events existed
        await session.commit()
    code, out = await run_cli(monkeypatch, capsys, factory, root, "events", "--all")
    assert code == 0 and f"{CONTOSO}: 3 created, 0 updated, 0 unchanged" in out
    code, out = await run_cli(
        monkeypatch, capsys, factory, root, "--json", "events", "--cik", "789019"
    )
    assert code == 0 and json.loads(out)["issuers"][0]["unchanged"] == 3
    missing = await run_cli(monkeypatch, capsys, factory, root, "events", "--cik", "555")
    assert missing[0] == 1 and "no issuer with SEC CIK 0000000555" in missing[1]


async def test_review_lists_what_the_normalizer_could_not_decide_and_changes_nothing(
    factory: Factory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    entries = [
        fact(OLD_K, "10-K", "2020-02-20", "2019-01-01", "2019-12-31", 400),
        fact(RECENT_Q, "10-Q", "2026-05-05", "2026-01-01", "2026-03-31", 140),
    ]
    payload = {
        "cik": int(CONTOSO),
        "entityName": "Contoso Ltd.",
        "facts": {
            "us-gaap": {
                "Revenues": {"label": "Revenues", "units": {"USD": entries}},
                # a standard concept the mapping has no rule for, in two periods
                "GoodwillImpairmentLoss": {
                    "label": "Goodwill impairment loss",
                    "units": {"USD": entries},
                },
                # a mapped concept in a unit the metric does not expect
                "Assets": {
                    "label": "Assets",
                    "units": {
                        "shares": [
                            {
                                "end": "2026-03-31",
                                "val": 5,
                                "accn": RECENT_Q,
                                "form": "10-Q",
                                "filed": "2026-05-05",
                            }
                        ]
                    },
                },
            },
            "contoso": {
                "WidgetsShipped": {"label": "Widgets shipped", "units": {"pure": entries[:1]}}
            },
        },
    }
    sub = write_zip(
        tmp_path / "submissions.zip",
        {
            f"CIK{CONTOSO}.json": submissions(
                CONTOSO,
                "Contoso Ltd.",
                [
                    (RECENT_K, "10-K", "2026-02-20", "2026-02-20T21:00:00.000Z"),
                    (RECENT_Q, "10-Q", "2026-05-05", "2026-05-05T20:00:00.000Z"),
                    (OLD_K, "10-K", "2020-02-20", "2020-02-20T21:00:00.000Z"),
                ],
            )
        },
    )
    facts_zip = write_zip(
        tmp_path / "companyfacts.zip", {f"CIK{CONTOSO}.json": json.dumps(payload).encode()}
    )
    root = tmp_path / "raw"
    await import_bulk(
        factory,
        RawArtifactStore(root),
        submissions_zip=sub,
        companyfacts_zip=facts_zip,
        retrieved_at=RETRIEVED,
    )
    async with factory() as session:
        before = (
            await session.execute(select(func.count()).select_from(NormalizedFinancialFactRow))
        ).scalar_one()

    code, out = await run_cli(monkeypatch, capsys, factory, root, "review", "--cik", "789019")
    assert code == 0
    assert f"{CONTOSO}: NEW_CUSTOM_CONCEPT 1, UNMAPPED_CONCEPT 1, UNIT_MISMATCH 1" in out
    assert "contoso:WidgetsShipped (pure) x1 - Widgets shipped" in out
    assert "us-gaap:GoodwillImpairmentLoss (USD) x2 - Goodwill impairment loss" in out
    assert "us-gaap:Assets (shares) x1" in out
    assert RECENT_Q in out  # where to look first

    code, out = await run_cli(monkeypatch, capsys, factory, root, "--json", "review", "--all")
    [issuer] = json.loads(out)["issuers"]
    assert issuer["totals"]["UNMAPPED_CONCEPT"] == 1 and issuer["totals"]["UNIT_MISMATCH"] == 1
    assert issuer["totals"]["NEW_CUSTOM_CONCEPT"] == 1  # an issuer-defined tag, never auto-mapped
    assert [i["kind"] for i in issuer["items"]] == [
        "NEW_CUSTOM_CONCEPT",
        "UNMAPPED_CONCEPT",
        "UNIT_MISMATCH",
    ]

    code, out = await run_cli(
        monkeypatch, capsys, factory, root, "review", "--cik", "789019", "--top", "0"
    )
    assert code == 2 and out.startswith("error:")
    missing = await run_cli(monkeypatch, capsys, factory, root, "review", "--cik", "555")
    assert missing[0] == 1 and "no issuer with SEC CIK 0000000555" in missing[1]
    assert (await run_cli(monkeypatch, capsys, factory, root, "review", "--cik", "abc"))[0] == 2

    async with factory() as session:  # reading the queue wrote nothing
        after = (
            await session.execute(select(func.count()).select_from(NormalizedFinancialFactRow))
        ).scalar_one()
        runs = (
            await session.execute(select(func.count()).select_from(NormalizationRunRow))
        ).scalar_one()
    assert after == before == 0 and runs == 0
