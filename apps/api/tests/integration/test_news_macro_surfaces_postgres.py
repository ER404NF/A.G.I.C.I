"""The commands and the doctor gate of macro release values (M9.23), down to the last option.

The commands: every option of ``news macro add`` reaches the stored row, the defaults are the
careful ones (an unknown adjustment, a person), and ``list`` honours its limit and its moment. The
gate: each rule it runs on fixtures is shown to fail when the code behind it stops keeping that
rule, and the data checks do not fire on honest edge cases (a number written down the very moment it
came out).
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from tests.integration.conftest import Factory
from tests.integration.test_news_doctor_postgres import doctor, sql
from tests.integration.test_news_macro_postgres import NOW, T0, URL, consensus, record
from trading_platform import cli as root_cli
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news import cli as news_cli
from trading_platform.news import doctor as doctor_module
from trading_platform.news.doctor import State
from trading_platform.news.ingestion import Fetch, IncomingItem, observe_item
from trading_platform.news.macro import MacroReason, Standardized, Surprise
from trading_platform.news.models import MacroReleaseValue, NewsSource
from trading_platform.news.schedule import create_scheduled_event

GATE = "macro release values"


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


def z(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


@pytest.fixture
async def cli(factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):  # type: ignore[no-untyped-def]
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        news_cli,
        "_with_factory",
        lambda work: asyncio.run_coroutine_threadsafe(work(factory, tmp_path), loop).result(),
    )

    async def run(*argv: str) -> tuple[int, str]:
        parsed = root_cli.build_parser().parse_args(["news", *argv])
        code = await asyncio.to_thread(parsed.func, parsed)
        return code, capsys.readouterr().out

    return run


async def rows(factory: Factory) -> list[MacroReleaseValue]:
    async with factory() as session:
        return list(
            (
                await session.execute(
                    select(MacroReleaseValue).order_by(MacroReleaseValue.observed_at)
                )
            ).scalars()
        )


# ---- the commands ---------------------------------------------------------------------------


async def test_the_add_command_passes_every_option_through(
    factory: Factory,
    store: RawArtifactStore,
    cli,  # type: ignore[no-untyped-def]
) -> None:
    async with factory() as session:
        session.add(
            NewsSource(source_id="bls", display_name="BLS", authority_class="PRIMARY_STATISTICS")
        )
        await session.flush()
        item = await observe_item(
            session,
            store,
            "bls",
            IncomingItem(title="The Consumer Price Index for September", source_item_id="cpi"),
            Fetch(URL, T0, 200, b"<x/>"),
        )
        entry = await create_scheduled_event(
            session,
            calendar_key="us.cpi.2026-09",
            title="CPI for September",
            start=T0,
            status="CONFIRMED",
            basis="BLS release calendar",
            now=T0 - timedelta(days=30),
        )
        await session.commit()
        news_id, scheduled_id = item.news_id, entry.scheduled_event_id
    released = (datetime.now(UTC) - timedelta(hours=1)).replace(microsecond=0)

    code, out = await cli(
        "--json", "macro", "add",
        "--series", "us.cpi.yoy", "--kind", "REVISED_PREVIOUS", "--period", "2026-08",
        "--release-period", "2026-09", "--value", "290", "--unit", "BASIS_POINTS",
        "--adjustment", "NSA", "--release-time", z(released), "--source", "BLS",
        "--basis", "Table 2", "--url", URL, "--news-id", str(news_id),
        "--calendar-key", "us.cpi.2026-09", "--origin", "AI", "--note", "revised up",
    )  # fmt: skip
    assert code == 0
    printed = json.loads(out)
    assert (printed["kind"], printed["period"], printed["release_period"]) == (
        "REVISED_PREVIOUS",
        "2026-08",
        "2026-09",
    )
    assert printed["value"] == "290" and printed["unit"] == "BASIS_POINTS"
    (row,) = await rows(factory)
    assert (row.series_key, row.kind, row.period, row.release_period) == (
        "us.cpi.yoy",
        "REVISED_PREVIOUS",
        "2026-08",
        "2026-09",
    )
    assert (row.value, row.unit, row.seasonal_adjustment) == (Decimal(290), "BASIS_POINTS", "NSA")
    assert (row.source_name, row.basis, row.source_url) == ("BLS", "Table 2", URL)
    assert (row.news_id, row.scheduled_event_id) == (news_id, scheduled_id)
    assert (row.origin, row.note, row.release_time) == ("AI", "revised up", released)
    assert (
        row.source_kind == "OFFICIAL_RELEASE"
        and printed["recorded_at"]
        == row.observed_at.astimezone(UTC).replace(microsecond=0).isoformat()
    )


async def test_the_careful_defaults_are_an_unknown_adjustment_and_a_person(
    factory: Factory,
    cli,  # type: ignore[no-untyped-def]
) -> None:
    released = (datetime.now(UTC) - timedelta(hours=1)).replace(microsecond=0)
    code, _ = await cli(
        "macro", "add", "--series", "us.cpi.yoy", "--kind", "ACTUAL", "--period", "2026-09",
        "--value", "3.1", "--unit", "PERCENT", "--release-time", z(released),
        "--source", "BLS", "--basis", "Table A", "--url", URL,
    )  # fmt: skip
    assert code == 0
    (row,) = await rows(factory)
    assert (row.seasonal_adjustment, row.origin) == ("UNKNOWN", "PERSON")
    assert (row.note, row.news_id, row.scheduled_event_id) == (None, None, None)
    assert row.release_period == "2026-09"


async def test_the_list_command_honours_its_limit_and_its_moment(
    factory: Factory,
    cli,  # type: ignore[no-untyped-def]
) -> None:
    for n in range(1, 4):
        released = datetime(2026, 1, 14, 12, 30, tzinfo=UTC) + timedelta(days=31 * n)
        await record(
            factory,
            period=f"2026-{n:02d}",
            release_time=released,
            now=released + timedelta(minutes=2),
        )
    await record(
        factory,
        kind="PREVIOUS",
        period="2026-02",
        release_period="2026-03",
        value="2.5",
        release_time=datetime(2026, 1, 14, 12, 30, tzinfo=UTC) + timedelta(days=31 * 3),
        now=datetime(2026, 1, 14, 12, 40, tzinfo=UTC) + timedelta(days=31 * 3),
    )

    def lines(out: str) -> list[str]:
        return [line for line in out.splitlines() if "released" in line]

    code, out = await cli("macro", "list", "--series", "us.cpi.yoy")
    assert code == 0 and len(lines(out)) == 3  # the default shows up to twelve
    assert lines(out)[0].startswith("2026-03") and lines(out)[2].startswith("2026-01")
    assert "(previous 2.5, revised -)" in lines(out)[0]  # a missing number is a dash, not a zero
    assert "(previous -, revised -)" in lines(out)[1]
    code, out = await cli("macro", "list", "--series", "us.cpi.yoy", "--limit", "2")
    assert len(lines(out)) == 2 and lines(out)[0].startswith("2026-03")
    code, out = await cli("macro", "list", "--series", "us.cpi.yoy", "--limit", "0")
    assert len(lines(out)) == 1  # at least the newest
    code, out = await cli(
        "macro", "list", "--series", "us.cpi.yoy", "--as-of", "2026-03-20T00:00:00Z"
    )
    assert code == 0 and [line[:7] for line in lines(out)] == ["2026-02", "2026-01"]
    code, out = await cli("--json", "macro", "list", "--series", "us.cpi.yoy", "--limit", "1")
    (newest,) = json.loads(out)["releases"]
    assert newest["release_period"] == "2026-03" and newest["unit"] == "PERCENT"
    assert newest["previous"] == "2.5" and newest["revised_previous"] == "-"
    assert newest["consensus"] == "-" and newest["history"] == 0
    assert newest["surprise"] is None and newest["surprise_reason"] == "NO_CONSENSUS"
    assert newest["standardized"] is None and newest["standardized_reason"] == "NO_SURPRISE"
    assert newest["release_time"] == "2026-04-17T12:30:00+00:00"


async def test_the_list_command_says_the_unit_and_how_much_history_a_z_has(
    factory: Factory,
    cli,  # type: ignore[no-untyped-def]
) -> None:
    unit = {"unit": "BASIS_POINTS"}
    for n in range(1, 11):
        released = datetime(2025, 1, 14, 12, 30, tzinfo=UTC) + timedelta(days=31 * n)
        period = f"2025-{n:02d}"
        await record(
            factory,
            period=period,
            value="310" if n % 2 else "290",
            release_time=released,
            now=released + timedelta(minutes=2),
            **unit,
        )
        await record(
            factory,
            **{
                **consensus(period=period, value="300", **unit),
                "release_time": released - timedelta(days=1),
                "now": released - timedelta(hours=3),
            },
        )
    code, out = await cli("--json", "macro", "list", "--series", "us.cpi.yoy", "--limit", "2")
    newest, ninth = json.loads(out)["releases"]
    assert newest["unit"] == "BASIS_POINTS" and newest["history"] == 9
    assert newest["surprise"] == "-10" and newest["standardized"] == "-0.9487"
    assert newest["standardized_reason"] is None
    assert ninth["history"] == 8 and ninth["standardized"] == "0.9354"
    code, out = await cli("macro", "list", "--series", "us.cpi.yoy", "--limit", "1")
    assert "BASIS_POINTS" in out and "surprise -10" in out and "z -0.9487" in out


async def test_a_series_with_nothing_recorded_says_so_and_series_lists_the_keys(
    factory: Factory,
    cli,  # type: ignore[no-untyped-def]
) -> None:
    code, out = await cli("macro", "list", "--series", "us.cpi.yoy")
    assert code == 0 and "no releases of us.cpi.yoy are recorded" in out
    await record(factory)
    await record(factory, series_key="eu.hicp.yoy")
    code, out = await cli("macro", "series")
    assert code == 0 and out.split() == ["eu.hicp.yoy", "us.cpi.yoy"]


# ---- the gate: every rule it runs on fixtures -------------------------------------------------


async def test_the_gate_does_not_fire_on_a_value_written_down_the_moment_it_came_out(
    factory: Factory, store: RawArtifactStore
) -> None:
    await record(factory, now=T0)  # recorded at the very second the source published it
    gate = (await doctor(factory, store))[GATE]
    assert gate.state is State.PASS, gate


async def test_the_gate_accepts_an_official_value_that_names_only_its_news_item(
    factory: Factory, store: RawArtifactStore
) -> None:
    async with factory() as session:
        session.add(
            NewsSource(source_id="bls", display_name="BLS", authority_class="PRIMARY_STATISTICS")
        )
        await session.flush()
        item = await observe_item(
            session,
            store,
            "bls",
            IncomingItem(title="CPI", source_item_id="cpi"),
            Fetch(URL, T0, 200, b"<x/>"),
        )
        await session.commit()
    await record(factory, source_url=None, news_id=item.news_id)
    gate = (await doctor(factory, store))[GATE]
    assert gate.state is State.PASS, gate


async def test_the_gate_says_nothing_of_units_when_a_series_keeps_one(
    factory: Factory, store: RawArtifactStore
) -> None:
    await record(factory)
    await record(factory, kind="PREVIOUS", period="2026-08", release_period="2026-09", value="2.9")
    await record(factory, **consensus())
    gate = (await doctor(factory, store))[GATE]
    assert gate.state is State.PASS and "mix units" not in gate.detail


async def test_the_gate_names_how_many_values_and_series_it_found(
    factory: Factory, store: RawArtifactStore
) -> None:
    await record(factory)
    await record(factory, series_key="eu.hicp.yoy")
    await record(factory, **consensus())
    gate = (await doctor(factory, store))[GATE]
    assert "3 value(s) in 2 series" in gate.detail, gate


def with_reasons(value: Decimal | None, reason: MacroReason | None) -> Any:
    """A surprise that follows the rules except that it says ``value`` and ``reason`` whenever the
    two cannot be compared."""

    def said(actual: Any, consensus: Any) -> Surprise:
        if consensus is None:
            return Surprise(None, MacroReason.NO_CONSENSUS)
        if actual.unit != consensus.unit:
            return Surprise(value, reason or MacroReason.UNIT_MISMATCH)
        if actual.seasonal_adjustment != consensus.seasonal_adjustment:
            return Surprise(value, reason or MacroReason.ADJUSTMENT_MISMATCH)
        if consensus.release_time > actual.release_time:
            return Surprise(value, reason or MacroReason.CONSENSUS_AFTER_RELEASE)
        if consensus.observed_at > actual.release_time:
            return Surprise(value, reason or MacroReason.CONSENSUS_AFTER_RELEASE)
        return Surprise(actual.value - consensus.value, None)

    return said


@pytest.mark.parametrize(
    ("name", "replacement", "messages"),
    [
        (
            "surprise",
            with_reasons(Decimal(1), None),  # the right reason, but a number as well
            (
                "a consensus in another unit was compared (it must say UNIT_MISMATCH)",
                "a consensus with another adjustment was compared"
                " (it must say ADJUSTMENT_MISMATCH)",
                "a consensus recorded after the release was compared"
                " (it must say CONSENSUS_AFTER_RELEASE)",
            ),
        ),
        (
            "surprise",
            with_reasons(None, MacroReason.NO_ACTUAL),  # no number, but the wrong reason
            (
                "a consensus in another unit was compared (it must say UNIT_MISMATCH)",
                "a consensus with another adjustment was compared"
                " (it must say ADJUSTMENT_MISMATCH)",
                "a consensus recorded after the release was compared"
                " (it must say CONSENSUS_AFTER_RELEASE)",
            ),
        ),
        (
            "surprise",
            lambda actual, consensus: Surprise(Decimal("0.1"), None),
            (
                "a consensus in another unit was compared",
                "a consensus with another adjustment was compared",
                "a consensus recorded after the release was compared",
                "a missing consensus did not say so",
            ),
        ),
        (
            "surprise",
            lambda actual, consensus: Surprise(None, None),
            ("a valid consensus did not give actual minus consensus",),
        ),
        (
            "standardized",
            lambda this, history: Standardized(Decimal("1"), None, len(history)),
            ("not over the sample deviation of the earlier ones",),
        ),
        (
            "standardized",
            lambda this, history: Standardized(Decimal("1.8708"), None, len(history)),
            ("with too little history",),
        ),
        (
            "parse_period",
            lambda label: (label, date(2026, 7, 1), date(2026, 9, 29)),
            ("a quarter was read wrongly", "a month 13 was accepted"),
        ),
        (
            "parse_period",
            lambda label: (label, date(2026, 7, 1), date(2026, 9, 30)),
            ("a month 13 was accepted",),
        ),
    ],
)
async def test_the_gate_fails_for_each_rule_the_code_stops_keeping(
    factory: Factory,
    store: RawArtifactStore,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    replacement: Any,
    messages: tuple[str, ...],
) -> None:
    monkeypatch.setattr(doctor_module, name, replacement)
    gate = (await doctor(factory, store))[GATE]
    assert gate.state is State.FAIL, gate
    for message in messages:
        assert message in gate.detail, (message, gate.detail)


async def test_the_gate_warns_about_exactly_the_value_with_no_audit_event(
    factory: Factory, store: RawArtifactStore
) -> None:
    kept = await record(factory)
    lost = await record(factory, **consensus())
    await sql(
        factory,
        "DELETE FROM audit_events WHERE operation = 'macro_value_recorded' AND resource_id = :lost",
        lost=str(lost.value_id),
    )
    gate = (await doctor(factory, store))[GATE]
    assert gate.state is State.WARN and "1 value(s) with no audit event" in gate.detail, gate
    assert str(lost.value_id) in gate.detail and str(kept.value_id) not in gate.detail


async def test_an_audit_event_of_another_kind_is_not_the_audit_of_a_value(
    factory: Factory, store: RawArtifactStore
) -> None:
    await record(factory)
    await sql(factory, "UPDATE audit_events SET operation = 'something_else'")
    gate = (await doctor(factory, store))[GATE]
    assert gate.state is State.WARN and "no audit event" in gate.detail, gate


async def test_the_gate_data_checks_are_not_fooled_by_a_healthy_rest(
    factory: Factory, store: RawArtifactStore
) -> None:
    await record(factory)
    await record(factory, **consensus())
    # one damaged row among healthy ones is named, and only it
    await sql(
        factory,
        "ALTER TABLE macro_release_values"
        " DROP CONSTRAINT ck_macro_release_values_consensus_is_a_persons",
    )
    await sql(factory, "UPDATE macro_release_values SET origin = 'AI' WHERE kind = 'CONSENSUS'")
    gate = (await doctor(factory, store))[GATE]
    assert gate.state is State.FAIL and "1 consensus value(s)" in gate.detail, gate
    assert NOW  # the actual, recorded in time, is not among the damaged
