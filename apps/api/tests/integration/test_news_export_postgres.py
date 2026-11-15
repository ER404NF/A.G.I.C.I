"""The point-in-time export on real PostgreSQL (M9.42 step 39, M9.14).

The rules under test: an export as of T holds exactly what the point-in-time reads show as of T
(held to the news and events APIs), and nothing available after T, whatever happened later (a
correction, a retraction, a link, a calendar revision); a later export only adds to the records of
an earlier one; the same data and moment give the same bytes; raw payload bytes are never written;
an existing directory is never overwritten and a failed export leaves nothing; and the verifier
catches a changed file, a missing record, an out-of-order line, a record from the future and a
missing manifest.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.conftest import Factory
from tests.integration.test_news_entity_resolution_postgres import (
    ACTION,
    MONETARY,
    T0,
    api,  # noqa: F401
    headline,
    register,
    registry,
    run,
)
from trading_platform import cli as root_cli
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news import cli as news_cli
from trading_platform.news import pit_export
from trading_platform.news.corrections import record_status
from trading_platform.news.domain.availability import LeakageError
from trading_platform.news.ingestion import Fetch, IncomingItem, observe_item
from trading_platform.news.link_corrections import retract_link
from trading_platform.news.models import EventEntityLink, MarketEvent, MarketEventNews, NewsItem
from trading_platform.news.pit_export import (
    CONTRACT,
    FILES,
    MANIFEST,
    ExportError,
    export_as_of,
    verify_export,
)
from trading_platform.news.schedule import create_scheduled_event, revise_scheduled_event

MINUTE = timedelta(minutes=1)
SECRET = b"<rss>SECRET-PAYLOAD-BYTES-THAT-MUST-NOT-BE-EXPORTED</rss>"


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


def at(minutes: int) -> datetime:
    return T0 + minutes * MINUTE


async def world(factory: Factory, store: RawArtifactStore) -> dict[str, object]:
    """Two events, a plain item, a correction, a retracted link and a revised calendar entry, at
    known minutes after T0."""

    ids = await registry(factory)
    await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Inc.")
    await register(factory, issuer=ids.target_issuer, name="Target Corporation", ambiguous=False)
    first = await headline(factory, store, f"{ACTION} against Acme Robotics Inc.", 1, at=at(1))
    await run(factory, at(2))
    async with factory() as session:
        await observe_item(
            session,
            store,
            "fed_press",
            IncomingItem(title="Notice about the weekly release schedule", source_item_id="plain"),
            Fetch(MONETARY, at(4), 200, SECRET),
        )
        await create_scheduled_event(
            session,
            calendar_key="fomc.2026-12",
            title="FOMC meeting",
            expected_event_type="CENTRAL_BANK_RATE_DECISION",
            start=datetime(2026, 12, 16, 19, 0, tzinfo=UTC),
            status="EXPECTED",
            basis="The Fed's published calendar.",
            now=at(5),
        )
        await session.commit()
    second = await headline(factory, store, f"{ACTION} against Target Corporation", 2, at=at(10))
    await run(factory, at(11))
    async with factory() as session:
        event = await session.get(MarketEvent, first)
        assert event is not None and event.primary_source_news_id is not None
        await record_status(
            session,
            event.primary_source_news_id,
            "CORRECTED",
            note="The Fed corrected the wording.",
            observed_at=at(30),
        )
        link = (
            (
                await session.execute(
                    select(EventEntityLink).where(
                        EventEntityLink.event_id == first, EventEntityLink.retracted_at.is_(None)
                    )
                )
            )
            .scalars()
            .first()
        )
        assert link is not None
        await retract_link(session, link.link_id, note="Wrong company.", now=at(40))
        await revise_scheduled_event(
            session,
            "fomc.2026-12",
            start=datetime(2026, 12, 16, 19, 0, tzinfo=UTC),
            end=None,
            status="CONFIRMED",
            basis="The Fed confirmed the date.",
            now=at(50),
        )
        await session.commit()
    return {"first": first, "second": second, "ids": ids}


def read(directory: Path, name: str) -> list[dict]:  # type: ignore[type-arg]
    return [json.loads(raw) for raw in (directory / name).read_bytes().splitlines()]


async def export(factory: Factory, moment: datetime, out: Path) -> dict:  # type: ignore[type-arg]
    async with factory() as session:
        return await export_as_of(session, moment, out)


def kinds(directory: Path) -> list[str]:
    return [row["kind"] for row in read(directory, "events.jsonl")]


# ---- what is in it -------------------------------------------------------------------------


async def test_an_export_holds_what_was_known_at_each_moment_and_nothing_later(
    factory: Factory, store: RawArtifactStore, tmp_path: Path
) -> None:
    await world(factory, store)
    early = tmp_path / "t5"
    await export(factory, at(5), early)
    assert [r["title"] for r in read(early, "items.jsonl")] == [
        f"{ACTION} against Acme Robotics Inc.",
        "Notice about the weekly release schedule",
    ]
    assert kinds(early) == ["EVENT_KNOWN", "LINK_ADDED"]
    assert [r["calendar_key"] for r in read(early, "scheduled.jsonl")] == ["fomc.2026-12"]
    assert [r["status"] for r in read(early, "scheduled.jsonl")] == ["EXPECTED"]

    middle = tmp_path / "t20"
    await export(factory, at(20), middle)
    assert kinds(middle) == ["EVENT_KNOWN", "LINK_ADDED", "EVENT_KNOWN", "LINK_ADDED"]
    assert len(read(middle, "items.jsonl")) == 3
    assert {r["status"] for r in read(middle, "items.jsonl")} == {"ACTIVE"}  # not yet corrected

    corrected = tmp_path / "t35"
    await export(factory, at(35), corrected)
    items = {r["canonical_url"] or r["title"]: r for r in read(corrected, "items.jsonl")}
    statuses = sorted(r["status"] for r in items.values())
    assert statuses == ["ACTIVE", "ACTIVE", "CORRECTED"]
    assert "EVENT_UPDATED" in kinds(corrected)
    assert "LINK_RETRACTED" not in kinds(corrected)  # that is at minute 40

    retracted = tmp_path / "t45"
    await export(factory, at(45), retracted)
    assert "LINK_RETRACTED" in kinds(retracted)
    assert [r["status"] for r in read(retracted, "scheduled.jsonl")] == ["EXPECTED"]

    late = tmp_path / "t60"
    await export(factory, at(60), late)
    assert [r["status"] for r in read(late, "scheduled.jsonl")] == ["EXPECTED", "CONFIRMED"]
    assert read(late, "events.jsonl")[-1]["kind"] == "LINK_RETRACTED"


async def test_an_item_shows_the_version_that_stood_at_the_moment_and_keeps_the_history(
    factory: Factory, store: RawArtifactStore, tmp_path: Path
) -> None:
    await world(factory, store)
    before, after = tmp_path / "before", tmp_path / "after"
    await export(factory, at(20), before)
    await export(factory, at(35), after)
    pick = lambda d: next(  # noqa: E731
        r for r in read(d, "items.jsonl") if r["title"] and "Acme" in r["title"]
    )
    assert (pick(before)["revision_number"], pick(before)["versions"]) == (1, 1)
    assert (pick(after)["revision_number"], pick(after)["versions"]) == (2, 2)
    assert pick(after)["status"] == "CORRECTED"
    revisions = read(after, "revisions.jsonl")
    acme = [r for r in revisions if "Acme" in r["title"]]
    assert [(r["revision_number"], r["status"], r["basis"]) for r in acme] == [
        (1, "ACTIVE", "PUBLISHER_FEED"),
        (2, "CORRECTED", "OPERATOR"),
    ]
    assert acme[1]["note"] == "The Fed corrected the wording."
    assert acme[1]["available_at"] == at(30).isoformat()  # the correction keeps its own time
    assert len(read(before, "revisions.jsonl")) == len(read(after, "revisions.jsonl")) - 1


async def test_every_record_says_when_it_became_available_and_none_is_later_than_the_moment(
    factory: Factory, store: RawArtifactStore, tmp_path: Path
) -> None:
    await world(factory, store)
    for minute in (0, 1, 2, 5, 10, 11, 29, 30, 31, 40, 50, 59):
        out = tmp_path / f"m{minute}"
        manifest = await export(factory, at(minute), out)
        latest = manifest["lookahead"]["latest_available_at"]
        assert latest is None or datetime.fromisoformat(latest) <= at(minute)
        for name in FILES:
            for row in read(out, name):
                assert datetime.fromisoformat(row["available_at"]) <= at(minute), (minute, name)
        assert verify_export(out) == []


async def test_the_moment_itself_is_inclusive(
    factory: Factory, store: RawArtifactStore, tmp_path: Path
) -> None:
    await world(factory, store)
    exactly, just_before = tmp_path / "exactly", tmp_path / "before"
    await export(factory, at(1), exactly)  # the first item was first seen at exactly minute 1
    await export(factory, at(1) - timedelta(microseconds=1), just_before)
    assert len(read(exactly, "items.jsonl")) == 1
    assert read(just_before, "items.jsonl") == []


async def test_a_version_recorded_at_exactly_the_moment_is_in_and_a_moment_earlier_it_is_not(
    factory: Factory, store: RawArtifactStore, tmp_path: Path
) -> None:
    await world(factory, store)  # the correction is recorded at minute 30
    at_it, before_it = tmp_path / "at", tmp_path / "before"
    await export(factory, at(30), at_it)
    await export(factory, at(30) - timedelta(microseconds=1), before_it)
    assert len(read(at_it, "revisions.jsonl")) == len(read(before_it, "revisions.jsonl")) + 1
    assert "CORRECTED" in {r["status"] for r in read(at_it, "items.jsonl")}
    assert "CORRECTED" not in {r["status"] for r in read(before_it, "items.jsonl")}
    assert "EVENT_UPDATED" in kinds(at_it) and "EVENT_UPDATED" not in kinds(before_it)


async def test_a_dataset_read_in_small_pages_is_the_same_bytes_as_one_read_in_large_pages(
    factory: Factory, store: RawArtifactStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await world(factory, store)
    async with (
        factory() as session
    ):  # seven items first seen in the same instant: ties at every edge
        for n in range(7):
            await observe_item(
                session,
                store,
                "fed_press",
                IncomingItem(title=f"Tied item number {n}", source_item_id=f"tie-{n}"),
                Fetch(MONETARY, at(15), 200, b"<x/>"),
            )
        await session.commit()
    big = await export(factory, at(60), tmp_path / "big")
    monkeypatch.setattr(pit_export, "BATCH", 2)
    small = await export(factory, at(60), tmp_path / "small")
    assert small == big  # every file's hash and count, so no record lost, repeated or reordered
    assert big["files"]["items.jsonl"]["records"] == 10
    assert len({r["news_id"] for r in read(tmp_path / "small", "items.jsonl")}) == 10
    assert big["files"]["events.jsonl"]["records"] > 2  # more than a page of the replay stream


async def test_the_manifest_says_what_the_dataset_is_and_what_it_leaves_out(
    factory: Factory, store: RawArtifactStore, tmp_path: Path
) -> None:
    await world(factory, store)
    manifest = await export(factory, at(35), tmp_path / "out")
    assert manifest["contract"] == CONTRACT and manifest["availability"] == "LIVE"
    assert manifest["as_of"] == at(35).isoformat()
    assert manifest["taxonomy_version"] and manifest["resolver_version"]
    assert "imported in bulk" in manifest["note"]
    assert any("raw payload bytes" in e for e in manifest["excluded"])
    assert any("after as_of" in e for e in manifest["excluded"])
    assert manifest["lookahead"]["result"] == "passed"
    assert manifest["lookahead"]["checked"] == sum(f["records"] for f in manifest["files"].values())
    assert manifest["lookahead"]["latest_available_at"] == at(30).isoformat()
    assert json.loads((tmp_path / "out" / MANIFEST).read_text()) == manifest


async def test_an_event_says_which_of_its_items_is_the_primary_one(
    factory: Factory, store: RawArtifactStore, tmp_path: Path
) -> None:
    built = await world(factory, store)
    async with factory() as session:
        event = await session.get(MarketEvent, built["first"])
        assert event is not None
        other = (
            await session.execute(
                select(NewsItem.news_id).where(NewsItem.source_item_id == "plain")
            )
        ).scalar_one()
        session.add(MarketEventNews(event_id=event.event_id, news_id=other))
        await session.commit()
    out = tmp_path / "out"
    await export(factory, at(60), out)
    rows = [r for r in read(out, "event_items.jsonl") if r["event_id"] == str(built["first"])]
    assert sorted(r["is_primary"] for r in rows) == [False, True]


async def test_a_later_export_only_adds_to_the_history_of_an_earlier_one(
    factory: Factory, store: RawArtifactStore, tmp_path: Path
) -> None:
    await world(factory, store)
    earlier, later = tmp_path / "earlier", tmp_path / "later"
    await export(factory, at(20), earlier)
    await export(factory, at(60), later)
    for name in ("revisions.jsonl", "events.jsonl", "event_items.jsonl", "scheduled.jsonl"):
        old = (earlier / name).read_bytes().splitlines()
        new = (later / name).read_bytes().splitlines()
        assert new[: len(old)] == old, name  # what was known stays exactly as it was recorded
    assert len(read(later, "items.jsonl")) == len(read(earlier, "items.jsonl"))


async def test_the_events_and_items_agree_with_the_point_in_time_apis(
    factory: Factory,
    store: RawArtifactStore,
    tmp_path: Path,
    api: TestClient,  # noqa: F811
) -> None:
    await world(factory, store)
    for minute in (5, 20, 35, 45, 60):
        out = tmp_path / f"m{minute}"
        await export(factory, at(minute), out)
        moment = at(minute).isoformat().replace("+00:00", "Z")
        with api:
            news = api.get("/api/v1/news", params={"as_of": moment, "limit": 100}).json()["items"]
            events = api.get("/api/v1/events", params={"as_of": moment, "limit": 100}).json()
        exported = {r["news_id"]: r for r in read(out, "items.jsonl")}
        assert set(exported) == {i["news_id"] for i in news}, minute
        for item in news:
            assert exported[item["news_id"]]["title"] == item["title"], minute
            assert exported[item["news_id"]]["status"] == item["status"], minute
        known = {r["event_id"] for r in read(out, "events.jsonl") if r["kind"] == "EVENT_KNOWN"}
        assert known == {e["event_id"] for e in events["events"]}, minute


async def test_raw_payload_bytes_are_never_written(
    factory: Factory, store: RawArtifactStore, tmp_path: Path
) -> None:
    await world(factory, store)
    out = tmp_path / "out"
    await export(factory, at(60), out)
    for path in out.iterdir():
        assert b"SECRET-PAYLOAD" not in path.read_bytes(), path.name


async def test_the_same_data_and_moment_give_the_same_bytes_and_one_hash(
    factory: Factory, store: RawArtifactStore, tmp_path: Path
) -> None:
    await world(factory, store)
    one = await export(factory, at(40), tmp_path / "one")
    two = await export(factory, at(40), tmp_path / "two")
    assert one == two
    for name in (*FILES, MANIFEST):
        assert (tmp_path / "one" / name).read_bytes() == (tmp_path / "two" / name).read_bytes()
    assert (
        one["dataset_sha256"]
        == hashlib.sha256(
            "\n".join(f"{n}:{one['files'][n]['sha256']}" for n in sorted(one["files"])).encode()
        ).hexdigest()
    )
    assert one["contract"] == CONTRACT and one["availability"] == "LIVE"
    other = await export(factory, at(41), tmp_path / "three")  # nothing happened in that minute
    assert other["as_of"] != one["as_of"]
    assert other["files"] == one["files"]  # the hash identifies the data, not the moment asked
    assert other["dataset_sha256"] == one["dataset_sha256"]


async def test_an_empty_database_gives_an_empty_but_whole_dataset(
    factory: Factory, tmp_path: Path
) -> None:
    manifest = await export(factory, at(0), tmp_path / "empty")
    assert [manifest["files"][n]["records"] for n in FILES] == [0, 0, 0, 0, 0]
    assert manifest["lookahead"]["latest_available_at"] is None
    assert verify_export(tmp_path / "empty") == []


# ---- what it refuses -----------------------------------------------------------------------


async def test_a_directory_in_the_way_is_never_overwritten_and_a_naive_time_is_refused(
    factory: Factory, store: RawArtifactStore, tmp_path: Path
) -> None:
    await world(factory, store)
    taken = tmp_path / "taken"
    taken.mkdir()
    (taken / "keep.txt").write_text("mine")
    with pytest.raises(ExportError, match="never overwritten"):
        await export(factory, at(5), taken)
    assert (taken / "keep.txt").read_text() == "mine" and len(list(taken.iterdir())) == 1
    file_in_the_way = tmp_path / "file"
    file_in_the_way.write_text("x")
    with pytest.raises(ExportError):
        await export(factory, at(5), file_in_the_way)
    with pytest.raises(ExportError, match="time zone"):
        await export(factory, datetime(2026, 10, 19, 12, 0), tmp_path / "naive")  # noqa: DTZ001
    assert not (tmp_path / "naive").exists()
    empty = tmp_path / "empty"
    empty.mkdir()
    await export(factory, at(5), empty)  # an existing EMPTY directory is fine
    assert (empty / MANIFEST).is_file()


async def test_a_record_from_the_future_fails_the_export_and_leaves_nothing_behind(
    factory: Factory,
    store: RawArtifactStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await world(factory, store)

    async def leaking(session, as_of):  # type: ignore[no-untyped-def]
        yield "leak", as_of + MINUTE, {"what": "from the future"}

    monkeypatch.setitem(pit_export._SOURCES, "scheduled.jsonl", leaking)  # noqa: SLF001
    out = tmp_path / "leaky"
    with pytest.raises(LeakageError, match="look-ahead"):
        await export(factory, at(20), out)
    assert not out.exists()


# ---- the verifier --------------------------------------------------------------------------


@pytest.fixture
async def good(factory: Factory, store: RawArtifactStore, tmp_path: Path) -> Path:
    await world(factory, store)
    out = tmp_path / "good"
    await export(factory, at(60), out)
    assert verify_export(out) == []
    return out


def rewrite(directory: Path, name: str, change: Callable[[list[bytes]], list[bytes]]) -> None:
    rows = (directory / name).read_bytes().splitlines()
    (directory / name).write_bytes(b"".join(r + b"\n" for r in change(rows)))


def reseal(directory: Path) -> None:
    """Make the manifest agree with the files, as a careful forger would."""

    manifest = json.loads((directory / MANIFEST).read_text())
    for name, entry in manifest["files"].items():
        data = (directory / name).read_bytes()
        entry["sha256"] = hashlib.sha256(data).hexdigest()
        entry["records"] = len(data.splitlines())
    manifest["dataset_sha256"] = pit_export.dataset_hash(manifest["files"])
    (directory / MANIFEST).write_text(json.dumps(manifest))


async def test_the_verifier_catches_a_changed_file(good: Path) -> None:
    rewrite(good, "items.jsonl", lambda rows: [rows[0].replace(b"Acme", b"Evil"), *rows[1:]])
    assert any("items.jsonl does not match its hash" in p for p in verify_export(good))


async def test_the_verifier_catches_a_missing_record_and_a_missing_file(good: Path) -> None:
    rewrite(good, "revisions.jsonl", lambda rows: rows[:-1])
    problems = verify_export(good)
    assert any("revisions.jsonl has" in p and "records" in p for p in problems)
    (good / "scheduled.jsonl").unlink()
    assert any("scheduled.jsonl is missing" in p for p in verify_export(good))


async def test_the_verifier_catches_a_record_from_the_future_even_in_a_resealed_dataset(
    good: Path,
) -> None:
    future = datetime.fromisoformat(json.loads((good / MANIFEST).read_text())["as_of"]) + MINUTE
    rewrite(
        good,
        "scheduled.jsonl",
        lambda rows: [*rows, json.dumps({"available_at": future.isoformat()}).encode()],
    )
    reseal(good)
    problems = verify_export(good)
    assert any("look-ahead" in p for p in problems), problems


async def test_the_verifier_catches_lines_out_of_order_and_unreadable_times(good: Path) -> None:
    rewrite(good, "revisions.jsonl", lambda rows: rows[::-1])
    reseal(good)
    assert any("revisions.jsonl line" in p and "out of order" in p for p in verify_export(good))
    rewrite(good, "revisions.jsonl", lambda rows: [b'{"no":"time"}', *rows])
    reseal(good)
    assert any("no readable available_at" in p for p in verify_export(good))
    rewrite(
        good, "revisions.jsonl", lambda rows: [b'{"available_at":"2026-10-19T12:00:00"}', *rows]
    )
    reseal(good)
    assert any("no zone" in p for p in verify_export(good))


async def test_the_verifier_catches_a_bad_manifest(good: Path) -> None:
    manifest = json.loads((good / MANIFEST).read_text())
    manifest["dataset_sha256"] = "0" * 64
    (good / MANIFEST).write_text(json.dumps(manifest))
    assert any("dataset hash" in p for p in verify_export(good))
    manifest["dataset_sha256"] = pit_export.dataset_hash(manifest["files"])
    manifest["contract"] = "other/9"
    (good / MANIFEST).write_text(json.dumps(manifest))
    assert any("contract" in p for p in verify_export(good))
    manifest["contract"] = CONTRACT
    manifest["as_of"] = "2026-10-19T12:00:00"
    (good / MANIFEST).write_text(json.dumps(manifest))
    assert verify_export(good) == ["as_of has no time zone"]
    (good / MANIFEST).write_text("not json")
    assert any("cannot be read" in p for p in verify_export(good))
    (good / MANIFEST).unlink()
    assert verify_export(good) == [f"{MANIFEST} is missing"]


async def test_the_verifier_notices_an_extra_file_and_a_file_outside_the_contract(
    good: Path,
) -> None:
    (good / "notes.txt").write_text("hello")
    assert any(
        "notes.txt is in the directory but not in the manifest" in p for p in verify_export(good)
    )
    (good / "notes.txt").unlink()
    manifest = json.loads((good / MANIFEST).read_text())
    manifest["files"]["extra.jsonl"] = {"records": 0, "sha256": hashlib.sha256(b"").hexdigest()}
    (good / "extra.jsonl").write_bytes(b"")
    manifest["dataset_sha256"] = pit_export.dataset_hash(manifest["files"])
    (good / MANIFEST).write_text(json.dumps(manifest))
    assert any("not part of the contract" in p for p in verify_export(good))


# ---- the commands --------------------------------------------------------------------------


async def test_the_commands_export_verify_and_refuse(
    factory: Factory,
    store: RawArtifactStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    await world(factory, store)
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        news_cli,
        "_with_factory",
        lambda work: asyncio.run_coroutine_threadsafe(work(factory, tmp_path), loop).result(),
    )

    async def cli(*argv: str) -> tuple[int, str]:
        args = root_cli.build_parser().parse_args(["news", *argv])
        code = await asyncio.to_thread(args.func, args)
        return code, capsys.readouterr().out

    out = tmp_path / "dataset"
    moment = at(35).isoformat().replace("+00:00", "Z")
    code, text = await cli("export", "--as-of", moment, "--out", str(out))
    assert code == 0
    assert f"exported what was known at {at(35).isoformat()}" in text
    assert "3 items" in text and "dataset sha256 " in text
    code, text = await cli("export-verify", str(out))
    assert code == 0 and "nothing from the future" in text
    code, text = await cli("--json", "export-verify", str(out))
    assert json.loads(text) == {"directory": str(out), "ok": True, "problems": []}

    code, text = await cli("--json", "export", "--as-of", moment, "--out", str(tmp_path / "again"))
    assert code == 0
    assert (
        json.loads(text)["dataset_sha256"]
        == json.loads((out / MANIFEST).read_text())["dataset_sha256"]
    )

    code, text = await cli("export", "--as-of", moment, "--out", str(out))
    assert code == 2 and "never overwritten" in text
    code, text = await cli("export", "--as-of", "2026-10-19T12:00:00", "--out", str(tmp_path / "x"))
    assert code == 2 and "time zone" in text
    code, text = await cli("export", "--as-of", "yesterday", "--out", str(tmp_path / "y"))
    assert code == 2 and "is not a as-of time" in text
    code, text = await cli("export-verify", str(tmp_path / "nowhere"))
    assert code == 2 and "is not a directory" in text

    rewrite(out, "items.jsonl", lambda rows: rows[:-1])
    code, text = await cli("export-verify", str(out))
    assert code == 1 and "items.jsonl" in text

    code, text = await cli("export", "--out", str(tmp_path / "now"))  # default: now
    assert code == 0 and (tmp_path / "now" / MANIFEST).is_file()
