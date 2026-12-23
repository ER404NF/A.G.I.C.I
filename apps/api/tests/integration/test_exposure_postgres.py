"""ADR-0105 over real PostgreSQL and the real HTTP stack, with a pretend internet.

The pretend internet answers with small saved pieces of real records and writes down every address
it was asked for. That list is what the privacy test compares.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.dependencies import get_db
from trading_platform.core.clock import FrozenClock
from trading_platform.core.config import Settings
from trading_platform.data_sources.config_loader import load_registry_from_yaml
from trading_platform.data_sources.directory_fetch import FetchedBody, FetchError
from trading_platform.db.models.audit_event import AuditEvent
from trading_platform.db.models.user import User
from trading_platform.exposure import policy
from trading_platform.exposure.collector import Collector
from trading_platform.exposure.models import (
    EventVersionRow,
    ExposureEventRow,
    FacilityRow,
    FacilitySnapshotRow,
    FootprintRow,
)

DATA = Path(__file__).resolve().parents[1] / "fixtures" / "data" / "exposure"
BASE = "http://testserver"
API = "/api/v1/exposure"
COOKIE = "trading_session_dev"
#: a holding name that appears in no public record, so finding it anywhere is a leak
SECRET = "Zyxwvut Private Holding"
GRIDS = {
    "atlas/ci38457511": "shakemap_atlas_window.xml",
    "us/ci38457511": "shakemap_us_window.xml",
    "us/tx2022wmmd": "shakemap_tx_window.xml",
}


def _quake(name: str) -> bytes:
    """The saved record, pointing at the small grids with their real checksums."""

    record = json.loads((DATA / name).read_bytes())
    maps = record["properties"]["products"]["shakemap"]
    kept = []
    for product in maps:
        file = GRIDS.get(f"{product['source']}/{product['code']}")
        if file is None and len(maps) > 1:
            continue
        content = (DATA / (file or "shakemap_tx_window.xml")).read_bytes()
        product["contents"]["download/grid.xml"].update(
            length=len(content), sha256=base64.b64encode(hashlib.sha256(content).digest()).decode()
        )
        kept.append(product)
    record["properties"]["products"]["shakemap"] = kept
    return json.dumps(record).encode()


@dataclass
class Internet:
    asked: list[str] = field(default_factory=list)
    answers: dict[str, bytes] = field(default_factory=dict)  # part of an address -> answer
    down: bool = False

    async def fetch(self, url: str) -> FetchedBody:
        self.asked.append(url)
        if self.down:
            raise FetchError("no network", transient=True)
        for part, content in self.answers.items():
            if part in url:
                return FetchedBody(url=url, content=content, etag=None, last_modified=None)
        raise FetchError("not found", status_code=404)


def _internet() -> Internet:
    ridgecrest, texas = _quake("usgs_ci38457511.json"), _quake("usgs_tx2022wmmd.json")
    net = Internet()
    for record in (ridgecrest, texas):
        for product in json.loads(record)["properties"]["products"]["shakemap"]:
            file = GRIDS.get(f"{product['source']}/{product['code']}", "shakemap_tx_window.xml")
            url = product["contents"]["download/grid.xml"]["url"]
            net.answers[url] = (DATA / file).read_bytes()
    years = {year: (DATA / f"epa_{year}.json").read_bytes() for year in (2017, 2021)}
    for year in range(2010, 2030):
        rows = len(json.loads(years[year])) if year in years else 0
        count = json.dumps([{"TOTALQUERYRESULTS": rows}]).encode()
        net.answers[f"/{year}/COUNT"] = count
        net.answers[f"/{year}/count"] = count
        if year in years:
            net.answers[f"/{year}/"] = years[year]
    net.answers["eventid=ci38457511"] = ridgecrest
    net.answers["eventid=tx2022wmmd"] = texas
    net.answers["all_month.geojson"] = b'{"type":"FeatureCollection","features":[]}'
    net.answers["api.weather.gov"] = (DATA / "nws_alerts.json").read_bytes()
    net.answers["CurrentStorms.json"] = (DATA / "nhc_storms.json").read_bytes()
    net.answers[".kmz"] = (DATA / "nhc_irma_wind.kmz").read_bytes()
    return net


@dataclass
class Env:
    client: httpx.AsyncClient
    csrf: dict[str, str]
    factory: Factory
    clock: FrozenClock
    net: Internet
    collector: Collector

    async def send(self, method: str, path: str, body: object = None) -> httpx.Response:
        return await self.client.request(method, f"{API}{path}", json=body, headers=self.csrf)

    async def get(self, path: str, **params: str) -> dict[str, Any]:
        response = await self.client.get(f"{API}{path}", params=params)
        assert response.status_code == 200, response.text
        return response.json()  # type: ignore[no-any-return]

    async def sign_in(self) -> None:
        body = {"email": "owner@example.com", "password": PASSWORD}
        assert (await self.client.post("/api/v1/auth/login", json=body)).status_code == 200
        self.csrf = {"X-CSRF-Token": self.client.cookies["trading_csrf"]}

    async def move_to(self, moment: datetime) -> None:
        """Another day. The old session has ended by then, so the user signs in again."""

        self.clock.set(moment)
        await self.sign_in()

    async def turn_on(self) -> None:
        assert (await self.send("PUT", "/enabled", {"enabled": True})).status_code == 204

    async def replay(self, event: str, year: int) -> str:
        """The user asks for one past earthquake and one EPA year."""

        await self.turn_on()
        await self.collector.collect_facilities(year)
        await self.collector.collect_one_quake(event)
        async with self.factory() as session:
            found = await session.scalar(
                select(ExposureEventRow.event_id).where(ExposureEventRow.source_event_id == event)
            )
        assert found is not None
        return str(found)

    async def hold(self, name: str, owner: str | None = None) -> str:
        assert (await self.send("POST", "/holdings", {"name": name})).status_code == 204
        holdings = (await self.get("/holdings"))["holdings"]
        holding_id = str(next(h["holding_id"] for h in holdings if h["name"] == name))
        if owner is not None:
            done = await self.send(
                "POST",
                "/matches",
                {
                    "holding_id": holding_id,
                    "owner_name": owner,
                    "is_match": True,
                    "basis": "Annual report",
                },
            )
            assert done.status_code == 204, done.text
        return holding_id


@pytest.fixture
async def env(settings_factory, factory: Factory) -> AsyncIterator[Env]:  # type: ignore[no-untyped-def]
    app, repo, clock, _ = build_auth_app(
        settings_factory, session_cookie_name=COOKIE, session_cookie_secure=False
    )
    owner = next(iter(repo.users.values()))
    async with factory() as session:
        session.add(
            User(id=owner.id, email=owner.email, password_hash="x", updated_at=owner.updated_at)
        )
        await session.commit()

    async def _db() -> AsyncIterator[Any]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    net = _internet()
    registry = load_registry_from_yaml(Settings().data_source_config)
    collector = Collector(factory, clock, net, registry)
    app.state.exposure_collector = collector
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE)
    try:
        made = Env(client, {}, factory, clock, net, collector)
        await made.sign_in()
        yield made
    finally:
        await client.aclose()


async def _count(env: Env, table: Any) -> int:
    async with env.factory() as session:
        return int(await session.scalar(select(func.count()).select_from(table)) or 0)


# -- access and the switch -------------------------------------------------------------------------


async def test_every_route_needs_the_owner_and_every_change_needs_csrf(env: Env) -> None:
    some = str(uuid.uuid4())
    reads = ["/status", "/holdings", f"/holdings/{some}/suggestions", "/events", f"/events/{some}"]
    reads += [f"/events/{some}/report", f"/events/{some}/sites.csv", f"/footprints/{some}/map"]
    writes: list[tuple[str, str, object]] = [
        ("PUT", "/enabled", {"enabled": True}),
        ("POST", "/check-now", None),
        ("POST", "/requests/earthquake", {"usgs_event_id": "ci38457511"}),
        ("POST", "/requests/facility-year", {"year": 2017}),
        ("POST", "/holdings", {"name": "X"}),
        ("POST", "/holdings/import", {"content": "X"}),
        ("DELETE", f"/holdings/{some}", None),
        ("POST", "/owners/search", {"text": "x"}),
        ("POST", "/matches", {"holding_id": some, "owner_name": "x", "is_match": True}),
        ("POST", f"/matches/{some}/undo", None),
    ]
    anonymous = httpx.AsyncClient(transport=env.client._transport, base_url=BASE)  # noqa: SLF001
    for path in reads:
        assert (await anonymous.get(API + path)).status_code == 401, path
    for method, path, body in writes:
        assert (await anonymous.request(method, API + path, json=body)).status_code in (401, 403)
        refused = await env.client.request(method, API + path, json=body)
        assert refused.status_code == 403, path
    await anonymous.aclose()


async def test_nothing_is_asked_for_until_the_user_turns_it_on(env: Env) -> None:
    assert (await env.get("/status"))["enabled"] is False
    assert await env.collector.enabled() is False
    for path, body in (
        ("/check-now", None),
        ("/requests/earthquake", {"usgs_event_id": "ci38457511"}),
        ("/requests/facility-year", {"year": 2017}),
    ):
        assert (await env.send("POST", path, body)).status_code == 409
    assert env.net.asked == [] and env.collector.requests() == []
    await env.turn_on()
    assert await env.collector.enabled() is True


# -- privacy ---------------------------------------------------------------------------------------


async def _collect_everything(env: Env) -> list[str]:
    env.net.asked.clear()
    for source in policy.SOURCES:
        await env.collector.collect(source)
    await env.collector.collect_one_quake("ci38457511")
    await env.collector.collect_one_quake("tx2022wmmd")
    return list(env.net.asked)


async def test_requests_are_identical_with_and_without_holdings(env: Env) -> None:
    """The whole collection twice from the same start: once with no holding, once with several."""

    await env.turn_on()
    without = await _collect_everything(env)
    await env.collector.collect_facilities(2017)  # so that its owner names can be matched
    await env.hold("Searles Valley Minerals", "SEARLES VALLEY MINERALS INC")
    await env.hold("Regency Energy Partners", "REGENCY ENERGY PARTNERS LP")
    await env.hold(SECRET)
    # back to the same start: only what was downloaded is removed
    async with env.factory() as session:
        for table in ("events", "facility_snapshots", "source_checks"):
            await session.execute(_delete(table))
        await session.commit()
    with_holdings = await _collect_everything(env)
    assert len(without) > 10
    assert with_holdings == without
    text = " ".join(with_holdings).lower()
    for word in ("searles", "regency", "zyxwvut"):
        assert word not in text


def _delete(table: str) -> Any:
    from sqlalchemy import text

    return text(f"DELETE FROM exposure_{table}")  # noqa: S608 - three fixed names above


async def test_a_holding_reaches_no_log_no_audit_line_and_no_address(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    event = await env.replay("ci38457511", 2017)
    csv = f"name,ticker\n{SECRET} Two,ZYXQ\n"
    for apply in (False, True):
        done = await env.send("POST", "/holdings/import", {"content": csv, "apply": apply})
        assert done.status_code == 200
    holding = await env.hold(SECRET, "SEARLES VALLEY MINERALS INC")
    await env.send("POST", "/owners/search", {"text": SECRET})
    # refusals too: an error must not repeat what was typed into a log
    await env.send("POST", "/holdings", {"name": SECRET})
    await env.send("POST", "/holdings", {"name": SECRET, "weight": 900})
    await env.get(f"/holdings/{holding}/suggestions")
    report = await env.client.get(f"{API}/events/{event}/report")
    assert SECRET in report.text  # the user's own file does name it
    match = (await env.get("/holdings"))["holdings"]
    ids = [m["match_id"] for h in match for m in h["matches"]]
    assert (await env.send("POST", f"/matches/{ids[0]}/undo")).status_code == 204
    assert (await env.send("DELETE", f"/holdings/{holding}")).status_code == 204

    assert "Zyxwvut" not in caplog.text and "ZYXQ" not in caplog.text
    async with env.factory() as session:
        rows = list(await session.scalars(select(AuditEvent)))
    written = " ".join(
        f"{r.category} {r.operation} {r.resource_type} {r.resource_id} {r.outcome} {r.metadata_}"
        for r in rows
    )
    for change in ("holdings_changed", "match_confirmed", "match_undone"):
        assert change in written  # the changes themselves are on record
    assert "Zyxwvut" not in written and "SEARLES" not in written


def test_the_assistant_knows_nothing_of_exposure() -> None:
    root = Path(policy.__file__).resolve().parents[1]
    for folder in ("assistant", "local_ai"):
        for file in (root / folder).rglob("*.py"):
            text = file.read_text(encoding="utf-8").lower()
            assert "trading_platform.exposure" not in text and "exposure_" not in text, file


def test_the_collector_cannot_read_a_holding() -> None:
    folder = Path(policy.__file__).resolve().parent
    for name in ("collector.py", "store.py", "policy.py"):
        text = (folder / name).read_text(encoding="utf-8")
        for word in ("ExposureHoldingRow", "OwnerMatchRow", "exposure.holdings", "exposure.view"):
            assert word not in text, name


# -- collecting ------------------------------------------------------------------------------------


async def test_collecting_twice_saves_nothing_twice(env: Env) -> None:
    await env.turn_on()
    tables = (FacilitySnapshotRow, FacilityRow, ExposureEventRow, EventVersionRow, FootprintRow)
    await _collect_everything(env)
    first = [await _count(env, table) for table in tables]
    await _collect_everything(env)
    assert [await _count(env, table) for table in tables] == first
    # one list, two earthquakes with three maps, two alerts, one storm
    assert first == [1, 18, 5, 5, 6]


async def test_a_new_map_version_is_added_and_the_old_one_stays(env: Env) -> None:
    event = await env.replay("tx2022wmmd", 2021)
    before = (await env.get(f"/events/{event}"))["footprints"]
    record = json.loads(env.net.answers["eventid=tx2022wmmd"])
    product = record["properties"]["products"]["shakemap"][0]
    product["updateTime"] += 86_400_000
    product["properties"]["version"] = "99"
    env.net.answers["eventid=tx2022wmmd"] = json.dumps(record).encode()
    await env.collector.collect_one_quake("tx2022wmmd")
    after = (await env.get(f"/events/{event}"))["footprints"]
    assert len(after) == len(before) + 1
    assert {f["footprint_id"] for f in before} < {f["footprint_id"] for f in after}


async def test_a_file_that_does_not_match_its_checksum_is_not_saved(env: Env) -> None:
    await env.turn_on()
    url = next(
        part for part in env.net.answers if part.endswith("grid.xml") and "ci38457511" not in part
    )
    env.net.answers[url] += b" "  # not a byte may differ
    asked = env.collector.ask("EARTHQUAKE", "tx2022wmmd")
    await env.collector.serve(asked)
    (done,) = env.collector.requests()
    assert done.state == "FAILED" and "checksum" in (done.message or "")
    assert await _count(env, FootprintRow) == 0


async def test_a_short_facility_answer_is_not_saved(env: Env) -> None:
    await env.turn_on()
    env.net.answers["/2017/COUNT"] = env.net.answers["/2017/count"] = (
        b'[{"TOTALQUERYRESULTS": 999}]'
    )
    await env.collector.serve(env.collector.ask("FACILITY_YEAR", "2017"))
    assert env.collector.requests()[0].state == "FAILED"
    assert await _count(env, FacilitySnapshotRow) == 0


async def test_a_source_that_stops_answering_is_shown_as_late(env: Env) -> None:
    await env.turn_on()
    await env.move_to(datetime(2026, 12, 24, tzinfo=UTC))
    await env.collector.collect(policy.NWS)
    alerts = {s["source_id"]: s for s in (await env.get("/status"))["sources"]}[policy.NWS]
    assert (alerts["stale"], alerts["last_error"], alerts["zone_only_alerts"]) == (False, None, 2)
    env.net.down = True
    await env.move_to(env.clock.now() + timedelta(hours=1))
    await env.collector.collect(policy.NWS)
    late = {s["source_id"]: s for s in (await env.get("/status"))["sources"]}[policy.NWS]
    assert late["stale"] is True and "could not be reached" in late["last_error"]
    assert late["last_success_at"] == alerts["last_success_at"]
    assert (await env.get("/events"))["events"]  # what was saved is still shown


# -- holdings and matches --------------------------------------------------------------------------


async def test_a_match_exists_only_after_the_user_confirms_it(env: Env) -> None:
    event = await env.replay("ci38457511", 2017)
    holding = await env.hold("Searles Valley Minerals")
    before = await env.get(f"/events/{event}")
    assert before["holdings"] == [] and before["coverage"]["holdings_without_match"] == 1
    (suggestion,) = (await env.get(f"/holdings/{holding}/suggestions"))["owners"]
    assert suggestion["name"] == "SEARLES VALLEY MINERALS INC"
    assert suggestion["reason"] == "SAME_NAME"
    # asking for suggestions links nothing
    assert (await env.get(f"/events/{event}"))["holdings"] == []

    body = {"holding_id": holding, "owner_name": suggestion["name"], "is_match": True}
    assert (await env.send("POST", "/matches", body)).status_code == 422  # no basis given
    done = await env.send("POST", "/matches", {**body, "basis": "Same company"})
    assert done.status_code == 204
    after = await env.get(f"/events/{event}")
    (hit,) = after["holdings"]
    assert (hit["name"], hit["sites"], hit["highest"]) == ("Searles Valley Minerals", 1, 7.2)
    assert "SEARLES VALLEY MINERALS INC" not in [o["name"] for o in after["unmatched_owners"]]

    (row,) = (await env.get("/holdings"))["holdings"]
    (match,) = row["matches"]
    assert match["basis"] == "Same company"
    assert (await env.send("POST", f"/matches/{match['match_id']}/undo")).status_code == 204
    assert (await env.get(f"/events/{event}"))["holdings"] == []


async def test_a_match_counts_only_between_its_dates(env: Env) -> None:
    event = await env.replay("ci38457511", 2017)  # July 2019
    holding = await env.hold("Searles Valley Minerals")
    body = {
        "holding_id": holding,
        "owner_name": "SEARLES VALLEY MINERALS INC",
        "is_match": True,
        "basis": "Bought in 2020",
        "valid_from": "2020-01-01",
    }
    assert (await env.send("POST", "/matches", body)).status_code == 204
    assert (await env.get(f"/events/{event}"))["holdings"] == []


async def test_a_name_epa_does_not_have_cannot_be_matched(env: Env) -> None:
    await env.replay("ci38457511", 2017)
    holding = await env.hold("Whatever")
    body = {"holding_id": holding, "owner_name": "NO SUCH", "is_match": True, "basis": "x"}
    assert (await env.send("POST", "/matches", body)).status_code in (404, 422)


async def test_a_csv_is_checked_first_and_only_then_added(env: Env) -> None:
    content = "name,ticker,weight\nExxon Mobil,XOM,5\n,BAD,1\n"
    checked = await env.send("POST", "/holdings/import", {"content": content})
    assert checked.json()["good"] == 1 and checked.json()["applied"] is False
    assert (await env.get("/holdings"))["holdings"] == []
    done = await env.send("POST", "/holdings/import", {"content": content, "apply": True})
    assert done.json()["applied"] is True
    (row,) = (await env.get("/holdings"))["holdings"]
    assert (row["name"], row["ticker"], row["weight"]) == ("Exxon Mobil", "XOM", "5")


# -- the exposure view -----------------------------------------------------------------------------


async def test_the_saved_samples_give_the_known_values(env: Env) -> None:
    ridgecrest = await env.get(f"/events/{await env.replay('ci38457511', 2017)}", year="2017")
    top = {s["name"]: s["value"] for s in ridgecrest["sites"] if s["value"] >= 7}
    assert top == {"ACE Cogeneration Company": 7.2, "Searles Valley Minerals": 7.2}
    assert ridgecrest["coverage"]["sites_in_year"] == 6
    texas = await env.get(f"/events/{await env.replay('tx2022wmmd', 2021)}", year="2021")
    top = texas["sites"][0]
    assert (top["name"], top["value"]) == ("Delaware Compressor Station", 6.0)
    strongest = await env.get(f"/events/{texas['event_id']}", year="2021", minimum="6")
    assert [s["name"] for s in strongest["sites"]] == ["Delaware Compressor Station"]
    shapes = await env.get(
        f"/footprints/{next(f['footprint_id'] for f in texas['footprints'] if f['used'])}/map"
    )
    assert [b["value"] for b in shapes["bands"]][-1] == 6


async def test_an_earlier_moment_shows_the_earlier_map_and_says_it_is_reconstructed(
    env: Env,
) -> None:
    event = await env.replay("ci38457511", 2017)
    now = await env.get(f"/events/{event}")
    then = await env.get(f"/events/{event}", as_of="2019-09-01T00:00:00Z")
    used = {
        key: next(f["product_id"] for f in view["footprints"] if f["used"])
        for key, view in (("now", now), ("then", then))
    }
    assert used == {"now": "atlas/ci38457511", "then": "us/ci38457511"}
    assert then["evidence"] == "RECONSTRUCTED" and then["as_of"] is not None
    assert then["footprint_record"]["evidence"] == "RECONSTRUCTED"
    later = next(f for f in then["footprints"] if f["product_id"] == "atlas/ci38457511")
    assert later["evidence"] is None  # it did not exist yet, and the answer says so
    # before the earthquake there is nothing to show
    early = await env.client.get(f"{API}/events/{event}", params={"as_of": "2019-01-01T00:00:00Z"})
    assert early.status_code == 404
    future = await env.client.get(f"{API}/events", params={"as_of": "2099-01-01T00:00:00Z"})
    assert future.status_code == 422


async def test_a_record_saved_as_it_was_published_is_observed(env: Env) -> None:
    await env.turn_on()
    sent = json.loads((DATA / "nws_alerts.json").read_bytes())["features"][0]["properties"]["sent"]
    await env.move_to(datetime.fromisoformat(sent).astimezone(UTC) + timedelta(minutes=5))
    await env.collector.collect(policy.NWS)
    await env.collector.collect_facilities(2021)
    await env.move_to(env.clock.now() + timedelta(hours=1))
    events = (await env.get("/events"))["events"]
    # the site list was saved minutes after the alert began, so only the alert itself is observed
    for event in events:
        view = await env.get(f"/events/{event['event_id']}")
        assert view["facility_record"]["evidence"] == "RECONSTRUCTED"
        assert event["evidence"] == view["evidence"] == "RECONSTRUCTED"
        assert view["event_record"]["evidence"] in ("OBSERVED", "RECONSTRUCTED")
    assert "OBSERVED" in {
        (await env.get(f"/events/{e['event_id']}"))["event_record"]["evidence"] for e in events
    }


async def test_the_list_and_the_event_give_the_same_label(env: Env) -> None:
    """Seen in the running app: a fresh event record hid that its map was an old copy."""

    await env.turn_on()
    sent = json.loads((DATA / "nws_alerts.json").read_bytes())["features"][0]["properties"]["sent"]
    alert = datetime.fromisoformat(sent).astimezone(UTC)
    await env.move_to(alert - timedelta(days=30))
    await env.collector.collect_facilities(2021)
    await env.move_to(alert + timedelta(minutes=5))
    await env.collector.collect(policy.NWS)
    await env.collector.collect_one_quake("ci38457511")
    await env.move_to(alert + timedelta(hours=1))
    labels = set()
    for event in (await env.get("/events"))["events"]:
        view = await env.get(f"/events/{event['event_id']}")
        assert event["evidence"] == view["evidence"], event["title"]
        labels.add(event["evidence"])
    assert labels == {"OBSERVED", "RECONSTRUCTED"}


async def test_weather_and_a_storm_are_shown_with_their_own_areas(env: Env) -> None:
    await env.turn_on()
    await env.move_to(datetime(2026, 12, 24, tzinfo=UTC))
    await env.collector.collect_facilities(2021)
    await env.collector.collect(policy.NWS)
    await env.collector.collect(policy.NHC)
    events = (await env.get("/events"))["events"]
    assert {e["kind"] for e in events} == {"WEATHER_ALERT", "STORM"}
    for event in events:
        view = await env.get(f"/events/{event['event_id']}")
        used = next(f["footprint_id"] for f in view["footprints"] if f["used"])
        shapes = await env.get(f"/footprints/{used}/map")
        assert shapes["areas"] and not shapes["bands"]
        assert any("cone" in line for line in view["limits"]) is (event["kind"] == "STORM")


# -- the report ------------------------------------------------------------------------------------


async def test_the_report_lists_what_it_must_and_runs_nothing(env: Env) -> None:
    event = await env.replay("ci38457511", 2017)
    await env.hold("<script>alert(1)</script> Searles", "SEARLES VALLEY MINERALS INC")
    page = await env.client.get(f"{API}/events/{event}/report", params={"year": "2017"})
    assert page.status_code == 200
    assert "attachment" in page.headers["content-disposition"]
    assert page.headers["cache-control"] == "no-store"
    text = page.text
    assert "<script" not in text and "&lt;script&gt;" in text
    for needed in (
        "Searles Valley Minerals",
        "Reconstructed",
        "SHA-256",
        "EPA year 2017",
        "atlas/ci38457511",
        "Owners not linked to a holding",
        "does not mean",
        "not proof of damage",
        "not financial advice",
    ):
        assert needed in text, needed
    table = await env.client.get(f"{API}/events/{event}/sites.csv", params={"year": "2017"})
    line = next(x for x in table.text.splitlines() if x.startswith("Searles Valley Minerals,"))
    assert ",7.2," in line and "&lt;" not in line


async def test_removing_a_holding_removes_its_matches(env: Env) -> None:
    event = await env.replay("ci38457511", 2017)
    holding = await env.hold("Searles", "SEARLES VALLEY MINERALS INC")
    assert (await env.send("DELETE", f"/holdings/{holding}")).status_code == 204
    assert (await env.get("/holdings"))["holdings"] == []
    assert (await env.get(f"/events/{event}"))["holdings"] == []
