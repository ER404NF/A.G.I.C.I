"""M8.65-M8.68 over real PostgreSQL: filings, point-in-time metric reads and provenance.

The world is the three-filing story from the normalization tests: Q1 revenue first filed as 100 in a
10-Q, a six-month total in the next 10-Q (so Q2 is derived), and Q1 restated to 95 as a comparative
in the 10-K. The hard acceptance test (M8.67) is that a read made as of before the 10-K cannot see
the restatement in ANY form.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.conftest import Factory
from tests.integration.test_fundamentals_normalize_postgres import (
    ACC_K,
    ACC_Q1,
    ACC_Q2,
    ACCEPTED,
    SEEN_AFTER,
    facts_payload,
    load_world,
)
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.dependencies import get_db
from trading_platform.fundamentals.events import sync_filing_events
from trading_platform.fundamentals.ingestion.jobs import ingest_companyfacts, ingest_submissions
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.fundamentals.models import (
    CompanyEventRow,
    NormalizationRunRow,
    NormalizedFinancialFactRow,
    RegulatoryFiling,
)
from trading_platform.fundamentals.normalization.pointintime import QueryMode
from trading_platform.fundamentals.normalization.service import (
    apply_supersession,
    normalize_issuer,
    value_as_of,
)
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus, RelationshipType
from trading_platform.instruments.models import Instrument, IssuerInstrumentLink, Venue

NORMALIZED_AT = datetime(2027, 3, 2, tzinfo=UTC)
K_KNOWN = ACCEPTED[ACC_K] + SEEN_AFTER
Q1_KNOWN = ACCEPTED[ACC_Q1] + SEEN_AFTER


def iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


@pytest.fixture
def api(settings_factory, factory: Factory):  # type: ignore[no-untyped-def]
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )

    async def real_session() -> AsyncIterator:  # type: ignore[type-arg]
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = real_session
    client = TestClient(app)
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
    return client


async def world(factory: Factory, store: RawArtifactStore) -> uuid.UUID:
    issuer_id = await load_world(factory, store)
    async with factory() as session:
        await normalize_issuer(session, issuer_id, now=NORMALIZED_AT)
        await session.commit()
    return issuer_id


def revenue(api: TestClient, issuer_id: uuid.UUID, query: str = "") -> dict:  # type: ignore[type-arg]
    response = api.get(f"/api/v1/issuers/{issuer_id}/metrics/revenue{query}")
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def q1(body: dict) -> dict | None:  # type: ignore[type-arg]
    found = [
        p
        for p in body["points"]
        if p["period_end"] == "2026-03-31" and p["period_semantics"] == "QUARTER_ONLY"
    ]
    return found[0] if found else None


# -- M8.67: the hard acceptance test ----------------------------------------------------------
async def test_a_read_as_of_before_the_restatement_cannot_see_it_in_any_form(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    just_before = K_KNOWN - timedelta(seconds=1)
    with api:
        body = revenue(api, issuer_id, f"?as_of={iso(just_before)}&period=quarterly")
    point = q1(body)
    assert point is not None and point["value"] == "100"
    assert point["origin"] == "REPORTED" and point["status"] == "NORMALIZED"
    assert point["knowledge_end"] is None  # nothing hints that the value was later replaced
    assert point["confirmed_by"] == []
    assert point["source"]["accession"] == ACC_Q1 and point["source"]["form"] == "10-Q"
    # the restating filing and its value are nowhere in the answer
    text = json.dumps(body)
    assert ACC_K not in text and '"95"' not in text and "SUPERSEDED" not in text
    assert body["knowledge_mode"] == "point_in_time" and body["as_of"] == iso(just_before)


async def test_the_restatement_appears_exactly_when_it_became_knowable(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    with api:
        at_k = revenue(api, issuer_id, f"?as_of={iso(K_KNOWN)}&period=quarterly")
        latest = revenue(api, issuer_id, "?knowledge_mode=latest&period=quarterly")
        default = revenue(api, issuer_id, "?period=quarterly")
        before_anything = revenue(api, issuer_id, f"?as_of={iso(Q1_KNOWN - timedelta(seconds=1))}")
    for body in (at_k, latest, default):
        point = q1(body)
        assert point is not None and point["value"] == "95"
        assert point["source"]["accession"] == ACC_K and point["source"]["form"] == "10-K"
        assert point["knowledge_start"] == iso(K_KNOWN)
    assert latest["knowledge_mode"] == default["knowledge_mode"] == "latest"
    assert latest["as_of"] is None
    assert before_anything["points"] == []  # not known yet: absent, never a later value


async def test_a_value_is_provenanced_to_its_filing_and_source_concept(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    with api:
        body = revenue(api, issuer_id, f"?as_of={iso(Q1_KNOWN)}&period=quarterly")
    point = q1(body)
    assert point is not None
    source = point["source"]
    assert source["regulator"] == "SEC" and source["concept"] == "us-gaap:Revenues"
    assert source["source_fact_id"] == point["source_fact_ids"][0]
    assert source["filing_id"] and source["url"] is None or source["url"].endswith(".htm")
    assert point["unit"] == "USD" and point["metric"] == "revenue"
    assert isinstance(point["value"], str)  # a decimal string, never a float


# -- derived values stay labelled and traceable -----------------------------------------------
async def test_a_derived_quarter_is_its_own_labelled_series_with_both_inputs(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    with api:
        quarterly = revenue(api, issuer_id, "?period=quarterly")
        everything = revenue(api, issuer_id)
        annual = revenue(api, issuer_id, "?period=annual")
    derived = [p for p in quarterly["points"] if p["origin"] == "DERIVED"]
    assert len(derived) == 1
    q2 = derived[0]
    assert q2["value"] == "110" and q2["formula"] == "YTD_2Q - Q1"
    assert (q2["period_start"], q2["period_end"]) == ("2026-04-01", "2026-06-30")
    assert len(q2["source_fact_ids"]) == 2 and q2["flags"] == ["DERIVED_QUARTER"]
    assert q2["source"]["concept"] is None and q2["source"]["source_fact_id"] is None
    # the six-month total is a filed value and shows only when no period filter is given
    assert {p["period_semantics"] for p in quarterly["points"]} == {"QUARTER_ONLY"}
    assert "YTD_2Q" in {p["period_semantics"] for p in everything["points"]}
    assert annual["points"] == []


async def test_balance_sheet_values_appear_under_either_period_view(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    with api:
        for period in ("quarterly", "annual"):
            body = api.get(
                f"/api/v1/issuers/{issuer_id}/metrics/total_assets?period={period}"
            ).json()
            assert [(p["instant_date"], p["value"]) for p in body["points"]] == [
                ("2026-06-30", "5000")
            ]


async def test_a_quarter_and_the_year_to_date_ending_the_same_day_stay_apart(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    # the real SEC shape: the Q2 10-Q reports BOTH the three-month and the six-month revenue
    payload = json.loads(facts_payload())
    payload["facts"]["us-gaap"]["Revenues"]["units"]["USD"].append(
        {
            "start": "2026-04-01",
            "end": "2026-06-30",
            "val": 115,
            "accn": ACC_Q2,
            "form": "10-Q",
            "filed": ACCEPTED[ACC_Q2].date().isoformat(),
        }
    )
    issuer_id = await load_world(factory, store)
    async with factory() as session:
        await ingest_companyfacts(
            session,
            store,
            content=json.dumps(payload).encode(),
            source_url="https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json?v=2",
            retrieved_at=datetime(2027, 3, 1, 1, tzinfo=UTC),
            issuer_name="Apple Inc.",
        )
        await normalize_issuer(session, issuer_id, now=NORMALIZED_AT)
        await session.commit()
    with api:
        body = revenue(api, issuer_id, "?period=quarterly")
        everything = revenue(api, issuer_id)
    q2 = [p for p in body["points"] if p["period_end"] == "2026-06-30"]
    assert [(p["origin"], p["value"]) for p in q2] == [("REPORTED", "115")]  # filed beats derived
    ytd = [p for p in everything["points"] if p["period_semantics"] == "YTD_2Q"]
    assert [p["value"] for p in ytd] == ["210"]

    async with factory() as session:
        with pytest.raises(ValueError, match="pass period_start"):
            await value_as_of(
                session,
                issuer_id,
                metric="revenue",
                unit="USD",
                mode=QueryMode.LATEST_KNOWN,
                period_end=date(2026, 6, 30),
            )
        quarter = await value_as_of(
            session,
            issuer_id,
            metric="revenue",
            unit="USD",
            mode=QueryMode.LATEST_KNOWN,
            period_end=date(2026, 6, 30),
            period_start=date(2026, 4, 1),
        )
        half = await value_as_of(
            session,
            issuer_id,
            metric="revenue",
            unit="USD",
            mode=QueryMode.LATEST_KNOWN,
            period_end=date(2026, 6, 30),
            period_start=date(2026, 1, 1),
        )
    assert quarter is not None and quarter.value == Decimal(115)
    assert half is not None and half.value == Decimal(210)


# -- overview ---------------------------------------------------------------------------------
async def test_the_overview_gives_each_metric_its_newest_knowable_value(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    with api:
        early = api.get(
            f"/api/v1/issuers/{issuer_id}/fundamentals?as_of={iso(Q1_KNOWN)}&period=quarterly"
        ).json()
        late = api.get(f"/api/v1/issuers/{issuer_id}/fundamentals?period=quarterly").json()
    assert list(early["metrics"]) == ["revenue"]  # assets were not yet known
    assert [p["value"] for p in early["metrics"]["revenue"]] == ["100"]
    assert list(late["metrics"]) == ["revenue", "total_assets"]
    assert [p["value"] for p in late["metrics"]["revenue"]] == ["110"]  # newest period, derived Q2
    assert late["currency"] == "reported" and early["knowledge_mode"] == "point_in_time"


# -- filings ----------------------------------------------------------------------------------
async def test_the_filing_history_is_newest_first_and_filterable(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    base = f"/api/v1/issuers/{issuer_id}/filings"
    with api:
        everything = api.get(base).json()
        tenq = api.get(f"{base}?form=10-Q").json()
        paged = api.get(f"{base}?limit=1&offset=1").json()
        amended_only = api.get(f"{base}?amendments=only").json()
        no_amendments = api.get(f"{base}?amendments=exclude").json()
        ranged = api.get(f"{base}?from=2026-06-01&to=2026-12-31").json()
        other_source = api.get(f"{base}?source=KAP").json()
    assert [f["accession"] for f in everything["filings"]] == [ACC_K, ACC_Q2, ACC_Q1]
    assert everything["total"] == 3
    assert [f["accession"] for f in tenq["filings"]] == [ACC_Q2, ACC_Q1] and tenq["total"] == 2
    assert [f["accession"] for f in paged["filings"]] == [ACC_Q2] and paged["total"] == 3
    assert amended_only["filings"] == [] and amended_only["total"] == 0
    assert no_amendments["total"] == 3
    assert [f["accession"] for f in ranged["filings"]] == [ACC_Q2]
    assert other_source["filings"] == []
    newest = everything["filings"][0]
    assert newest["form_type"] == "10-K" and newest["in_v1_scope"] and not newest["is_amendment"]
    # three different times stay three fields, and knowledge_start is the later of two of them
    assert newest["filed_date"] == "2027-02-20"
    assert newest["accepted_at"] == iso(ACCEPTED[ACC_K])
    assert newest["first_observed_at"] == iso(K_KNOWN)
    assert newest["knowledge_start"] == iso(K_KNOWN)


async def test_one_filing_and_the_facts_it_carries(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    async with factory() as session:
        filings = {
            f.source_filing_id: f.filing_id
            for f in (await session.execute(select(RegulatoryFiling))).scalars()
        }
    with api:
        detail = api.get(f"/api/v1/filings/{filings[ACC_Q1]}").json()
        first = api.get(f"/api/v1/filings/{filings[ACC_Q1]}/facts").json()
        last = api.get(f"/api/v1/filings/{filings[ACC_K]}/facts").json()
    assert detail["accession"] == ACC_Q1 and detail["issuer_id"] == str(issuer_id)
    # the first 10-Q said revenue was 100 even though a later filing replaced it: this view is
    # what the filing said, so the replaced value is shown with its end of life
    [said] = [f for f in first["facts"] if f["metric"] == "revenue"]
    assert said["value"] == "100" and said["status"] == "SUPERSEDED"
    assert said["knowledge_end"] == iso(K_KNOWN)
    assert said["source"]["accession"] == ACC_Q1
    assert [f["value"] for f in last["facts"] if f["metric"] == "revenue"] == ["95"]
    assert first["filing"]["accession"] == ACC_Q1 and "what the filing said" in first["note"]


# -- parameters and errors --------------------------------------------------------------------
async def test_contradictory_or_unserved_parameters_are_refused_not_ignored(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    base = f"/api/v1/issuers/{issuer_id}/metrics/revenue"
    moment = iso(K_KNOWN)
    with api:
        naive = api.get(f"{base}?as_of=2026-09-01T00:00:00")
        both = api.get(f"{base}?as_of={moment}&knowledge_mode=latest")
        bare = api.get(f"{base}?knowledge_mode=point_in_time")
        ttm = api.get(f"/api/v1/issuers/{issuer_id}/metrics/basic_eps?period=ttm")
        ttm_balance = api.get(f"/api/v1/issuers/{issuer_id}/metrics/total_assets?period=ttm")
        euro = api.get(f"{base}?currency=EUR")
        scope = api.get(f"{base}?consolidation=consolidated")
        reported = api.get(f"{base}?currency=reported")
        backwards = api.get(f"{base}?period_from=2026-12-31&period_to=2026-01-01")
    assert naive.status_code == 422 and "time zone" in naive.text
    assert both.status_code == 422 and "knowledge_mode=latest" in both.text
    assert bare.status_code == 422 and "needs `as_of`" in bare.text
    assert ttm.status_code == 422 and "not defined" in ttm.text and "per-share" in ttm.text
    assert ttm_balance.status_code == 422
    assert euro.status_code == 422 and "conversion" in euro.text
    assert scope.status_code == 422 and "consolidation" in scope.text
    assert reported.status_code == 200
    assert backwards.status_code == 422


async def test_unknown_things_are_404_and_the_routes_need_the_owner(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    nobody = uuid.uuid4()
    with api:
        assert api.get(f"/api/v1/issuers/{issuer_id}/metrics/not_a_metric").status_code == 404
        assert api.get(f"/api/v1/issuers/{nobody}/metrics/revenue").status_code == 404
        assert api.get(f"/api/v1/issuers/{nobody}/filings").status_code == 404
        assert api.get(f"/api/v1/issuers/{nobody}/fundamentals").status_code == 404
        assert api.get(f"/api/v1/filings/{nobody}").status_code == 404
        assert api.get(f"/api/v1/filings/{nobody}/facts").status_code == 404
        assert (
            api.get(
                f"/api/v1/issuers/{issuer_id}/filings?from=2027-01-01&to=2026-01-01"
            ).status_code
            == 422
        )
        api.cookies.clear()
        for path in (
            f"/api/v1/issuers/{issuer_id}/filings",
            f"/api/v1/issuers/{issuer_id}/metrics/revenue",
            f"/api/v1/issuers/{issuer_id}/fundamentals",
            f"/api/v1/filings/{nobody}",
            f"/api/v1/filings/{nobody}/facts",
        ):
            assert api.get(path).status_code == 401, path


async def test_the_api_serves_exactly_what_the_database_holds(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    """No arithmetic happens on the way out: every served value is a stored value."""

    issuer_id = await world(factory, store)
    async with factory() as session:
        stored = {
            str(r.normalized_fact_id): r
            for r in (await session.execute(select(NormalizedFinancialFactRow))).scalars()
        }
    with api:
        body = api.get(f"/api/v1/issuers/{issuer_id}/fundamentals?periods=20").json()
    served = [p for points in body["metrics"].values() for p in points]
    assert served
    held = {
        (r.canonical_metric, r.period_start, r.period_end, r.instant_date, r.value)
        for r in stored.values()
    }
    for p in served:
        key = (
            p["metric"],
            date.fromisoformat(p["period_start"]) if p["period_start"] else None,
            date.fromisoformat(p["period_end"]) if p["period_end"] else None,
            date.fromisoformat(p["instant_date"]) if p["instant_date"] else None,
            Decimal(p["value"]),
        )
        assert key in held, p


# -- trailing twelve months (M8.38) -----------------------------------------------------------
CIK = "789019"
# (accession, form, accepted, quarter start, quarter end, revenue as first filed)
QUARTERS = [
    (
        "0000789019-25-000001",
        "10-Q",
        datetime(2025, 5, 5, 20, 0, tzinfo=UTC),
        "2025-01-01",
        "2025-03-31",
        100,
    ),
    (
        "0000789019-25-000002",
        "10-Q",
        datetime(2025, 8, 5, 20, 0, tzinfo=UTC),
        "2025-04-01",
        "2025-06-30",
        110,
    ),
    (
        "0000789019-25-000003",
        "10-Q",
        datetime(2025, 11, 5, 20, 0, tzinfo=UTC),
        "2025-07-01",
        "2025-09-30",
        120,
    ),
    (
        "0000789019-26-000004",
        "10-K",
        datetime(2026, 2, 20, 21, 0, tzinfo=UTC),
        "2025-10-01",
        "2025-12-31",
        130,
    ),
    (
        "0000789019-26-000005",
        "10-Q",
        datetime(2026, 5, 5, 20, 0, tzinfo=UTC),
        "2026-01-01",
        "2026-03-31",
        140,
    ),
]
LAST_KNOWN = QUARTERS[-1][2] + SEEN_AFTER
LAST_ACCESSION = QUARTERS[-1][0]
RESTATED_Q2 = 112  # the Q2 2025 figure, restated as a comparative in the last filing


async def ttm_world(
    factory: Factory,
    store: RawArtifactStore,
    *,
    skip: tuple[str, ...] = (),
    restate: bool = False,
    q2_as_half_year: bool = False,
) -> uuid.UUID:
    """Five consecutive filed quarters of revenue; a live watcher sees each moments after the
    regulator stamps it. ``skip`` leaves a quarter out entirely, ``restate`` has the last filing
    report a different Q2 2025 figure, ``q2_as_half_year`` has the Q2 10-Q give only the six-month
    total (210), so the quarter exists only as a derivation."""

    kept = [q for q in QUARTERS if q[4] not in skip]
    issuer_id = None
    for i in range(len(kept)):
        upto = kept[: i + 1]
        content = json.dumps(
            {
                "cik": CIK,
                "name": "Contoso Ltd.",
                "filings": {
                    "recent": {
                        "accessionNumber": [q[0] for q in upto],
                        "filingDate": [q[2].date().isoformat() for q in upto],
                        "acceptanceDateTime": [
                            q[2].isoformat().replace("+00:00", ".000Z") for q in upto
                        ],
                        "form": [q[1] for q in upto],
                        "primaryDocument": [f"{q[0]}.htm" for q in upto],
                    }
                },
            }
        ).encode()
        async with factory() as session:
            result = await ingest_submissions(
                session,
                store,
                content=content,
                source_url=f"https://data.sec.gov/submissions/CIK{CIK.zfill(10)}.json",
                retrieved_at=kept[i][2] + SEEN_AFTER,
            )
            await session.commit()
        issuer_id = result.issuer_id
    assert issuer_id is not None
    entries = [
        {
            "start": q[3],
            "end": q[4],
            "val": q[5],
            "accn": q[0],
            "form": q[1],
            "filed": q[2].date().isoformat(),
        }
        for q in kept
    ]
    if q2_as_half_year:
        q2 = QUARTERS[1]
        entries = [e for e in entries if e["end"] != q2[4]]
        entries.append(
            {
                "start": QUARTERS[0][3],
                "end": q2[4],
                "val": 210,
                "accn": q2[0],
                "form": q2[1],
                "filed": q2[2].date().isoformat(),
            }
        )
    if restate:
        last = kept[-1]
        entries.append(
            {
                "start": QUARTERS[1][3],
                "end": QUARTERS[1][4],
                "val": RESTATED_Q2,
                "accn": last[0],
                "form": last[1],
                "filed": last[2].date().isoformat(),
            }
        )
    payload = {
        "cik": int(CIK),
        "facts": {"us-gaap": {"Revenues": {"label": "Revenues", "units": {"USD": entries}}}},
    }
    async with factory() as session:
        await ingest_companyfacts(
            session,
            store,
            content=json.dumps(payload).encode(),
            source_url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{CIK.zfill(10)}.json",
            retrieved_at=LAST_KNOWN + timedelta(days=1),
            issuer_name="Contoso Ltd.",
        )
        await normalize_issuer(session, issuer_id, now=LAST_KNOWN + timedelta(days=2))
        await session.commit()
    return issuer_id


def by_quarter(body: dict) -> dict[str, dict]:  # type: ignore[type-arg]
    return {p["quarter_end"]: p for p in body["points"]}


async def test_ttm_is_the_sum_of_the_four_latest_quarters_with_full_provenance(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await ttm_world(factory, store)
    with api:
        body = api.get(f"/api/v1/issuers/{issuer_id}/metrics/revenue?period=ttm").json()
    points = by_quarter(body)
    assert body["period"] == "ttm" and body["result_metric"] == "ttm_revenue"
    assert body["knowledge_mode"] == "latest"
    last = points["2026-03-31"]
    assert (last["status"], last["value"], last["unit"]) == ("COMPUTED", "500", "USD")  # 110..140
    assert last["origin"] == "DERIVED" and last["formula"] == "Q0 + Q-1 + Q-2 + Q-3"
    assert last["formula_version"] == "derived-v1" and len(last["input_fact_ids"]) == 4
    assert (last["period_start"], last["period_end"]) == ("2025-04-01", "2026-03-31")
    assert last["knowledge_start"] == iso(LAST_KNOWN)  # knowable when its latest input was
    assert last["calculated_at"]  # when it was computed: never presented as filed
    assert points["2025-12-31"]["value"] == "460"  # 100+110+120+130
    # fewer than four quarters is withheld with the reason, never summed short
    for early in ("2025-03-31", "2025-06-30", "2025-09-30"):
        assert points[early]["status"] == "UNAVAILABLE" and points[early]["value"] is None
        assert points[early]["reason"] == "MISSING_QUARTER"


async def test_ttm_as_of_before_a_restatement_never_uses_the_restated_quarter(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await ttm_world(factory, store, restate=True)
    base = f"/api/v1/issuers/{issuer_id}/metrics/revenue?period=ttm"
    before = LAST_KNOWN - timedelta(seconds=1)
    with api:
        early = api.get(f"{base}&as_of={iso(before)}").json()
        late = api.get(f"{base}&as_of={iso(LAST_KNOWN)}").json()
        latest = api.get(base).json()
    # one second before the last filing: its quarter is unknown and Q2 still has its first value
    assert by_quarter(early)["2025-12-31"]["value"] == "460"
    assert "2026-03-31" not in by_quarter(early)
    text = json.dumps(early)
    assert LAST_ACCESSION not in text and "462" not in text
    assert all(
        datetime.fromisoformat(p["knowledge_start"].replace("Z", "+00:00")) <= before
        for p in early["points"]
        if p["knowledge_start"]
    )
    # once the last filing is knowable, the restated Q2 flows into every window that contains it
    for body in (late, latest):
        points = by_quarter(body)
        assert points["2025-12-31"]["value"] == "462"  # 100+112+120+130
        assert points["2026-03-31"]["value"] == "502"  # 112+120+130+140


async def test_a_missing_quarter_withholds_ttm_instead_of_summing_across_the_gap(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await ttm_world(factory, store, skip=("2025-09-30",))
    with api:
        body = api.get(f"/api/v1/issuers/{issuer_id}/metrics/revenue?period=ttm").json()
    last = by_quarter(body)["2026-03-31"]
    assert last["status"] == "UNAVAILABLE" and last["value"] is None
    assert last["reason"] == "MISSING_QUARTER"
    assert all(p["status"] == "UNAVAILABLE" for p in body["points"])


async def test_ttm_range_and_limit_apply_to_the_quarter_the_window_ends_on(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await ttm_world(factory, store)
    base = f"/api/v1/issuers/{issuer_id}/metrics/revenue?period=ttm"
    with api:
        ranged = api.get(f"{base}&period_from=2025-12-31").json()
        newest = api.get(f"{base}&limit=1").json()
        overview = api.get(f"/api/v1/issuers/{issuer_id}/fundamentals?period=ttm").json()
        wide = api.get(f"/api/v1/issuers/{issuer_id}/fundamentals?period=ttm&periods=2").json()
    # the range cuts the output, not the quarters read: the 2025-12-31 window still sums 4 quarters
    assert [(p["quarter_end"], p["value"]) for p in ranged["points"]] == [
        ("2025-12-31", "460"),
        ("2026-03-31", "500"),
    ]
    assert [p["quarter_end"] for p in newest["points"]] == ["2026-03-31"]
    assert list(overview["metrics"]) == ["revenue"] and overview["period"] == "ttm"
    assert [p["value"] for p in overview["metrics"]["revenue"]] == ["500"]
    assert [p["value"] for p in wide["metrics"]["revenue"]] == ["460", "500"]


async def test_a_derived_quarter_can_feed_a_ttm_and_says_so(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await ttm_world(factory, store, q2_as_half_year=True)
    with api:
        body = api.get(f"/api/v1/issuers/{issuer_id}/metrics/revenue?period=ttm").json()
    points = by_quarter(body)
    assert points["2025-12-31"]["value"] == "460"  # 100 + (210 - 100) + 120 + 130
    assert points["2025-12-31"]["flags"] == ["INCLUDES_DERIVED_QUARTER"]
    assert points["2026-03-31"]["value"] == "500"  # (210 - 100) + 120 + 130 + 140
    assert points["2026-03-31"]["flags"] == ["INCLUDES_DERIVED_QUARTER"]  # Q2 2025 is still in it


async def test_a_filed_quarter_replaces_an_earlier_derivation_once_it_is_knowable(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    # Q2 first exists only as 210 - 100 = 110; the last filing later reports the quarter (111)
    issuer_id = await ttm_world(factory, store, q2_as_half_year=True)
    later = {
        "cik": int(CIK),
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "label": "Revenues",
                    "units": {
                        "USD": [
                            {
                                "start": QUARTERS[1][3],
                                "end": QUARTERS[1][4],
                                "val": 111,
                                "accn": LAST_ACCESSION,
                                "form": "10-Q",
                                "filed": QUARTERS[-1][2].date().isoformat(),
                            }
                        ]
                    },
                }
            }
        },
    }
    async with factory() as session:
        await ingest_companyfacts(
            session,
            store,
            content=json.dumps(later).encode(),
            source_url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{CIK.zfill(10)}.json?later",
            retrieved_at=LAST_KNOWN + timedelta(days=3),
            issuer_name="Contoso Ltd.",
        )
        await normalize_issuer(session, issuer_id, now=LAST_KNOWN + timedelta(days=4))
        await session.commit()
    base = f"/api/v1/issuers/{issuer_id}/metrics/revenue"
    before = f"as_of={iso(LAST_KNOWN - timedelta(seconds=1))}"
    with api:
        ttm_before = api.get(f"{base}?period=ttm&{before}").json()
        ttm_after = api.get(f"{base}?period=ttm").json()
        q_before = api.get(f"{base}?period=quarterly&{before}").json()
        q_after = api.get(f"{base}?period=quarterly").json()

    def q2(body: dict) -> list[tuple[str, str]]:  # type: ignore[type-arg]
        return [
            (p["origin"], p["value"]) for p in body["points"] if p["period_end"] == "2025-06-30"
        ]

    # before the filing that reports it, the derivation is all anyone could know
    assert q2(q_before) == [("DERIVED", "110")]
    assert by_quarter(ttm_before)["2025-12-31"]["value"] == "460"
    assert by_quarter(ttm_before)["2025-12-31"]["flags"] == ["INCLUDES_DERIVED_QUARTER"]
    # afterwards only the filed value is served, and the TTM stops saying it includes a derivation
    assert q2(q_after) == [("REPORTED", "111")]
    assert by_quarter(ttm_after)["2025-12-31"]["value"] == "461"  # 100 + 111 + 120 + 130
    assert by_quarter(ttm_after)["2025-12-31"]["flags"] == []


# -- reprocessing (M8.76, M8.77) --------------------------------------------------------------
async def test_readers_follow_the_newest_normalization_run_and_old_rows_stay_auditable(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await world(factory, store)
    v2 = "us-gaap-map-v2"
    q1_end = date(2026, 3, 31)
    async with factory() as session:
        v1_rows = (
            (
                await session.execute(
                    select(NormalizedFinancialFactRow).where(
                        NormalizedFinancialFactRow.value_origin == "REPORTED"
                    )
                )
            )
            .scalars()
            .all()
        )
        # a reprocessing under which Q1 revenue reads as 95 in the ORIGINAL 10-Q too: in this
        # reading there was never a restatement. Everything else is read as before.
        for old in v1_rows:
            reads_as_95 = old.canonical_metric == "revenue" and old.period_end == q1_end
            session.add(
                NormalizedFinancialFactRow(
                    normalized_fact_id=uuid.uuid4(),
                    issuer_id=old.issuer_id,
                    filing_id=old.filing_id,
                    canonical_metric=old.canonical_metric,
                    value=Decimal(95) if reads_as_95 else old.value,
                    unit=old.unit,
                    period_start=old.period_start,
                    period_end=old.period_end,
                    instant_date=old.instant_date,
                    period_semantics=old.period_semantics,
                    filing_fiscal_year=old.filing_fiscal_year,
                    filing_fiscal_period=old.filing_fiscal_period,
                    value_origin=old.value_origin,
                    status="NORMALIZED",
                    flags=list(old.flags),
                    formula=old.formula,
                    source_fact_ids=list(old.source_fact_ids),
                    mapping_version=v2,
                    parser_version=old.parser_version,
                    knowledge_start=old.knowledge_start,
                )
            )
        await session.commit()
        total = len(v1_rows)
    base = f"/api/v1/issuers/{issuer_id}/metrics/revenue?period=quarterly"
    before_k = f"as_of={iso(K_KNOWN - timedelta(seconds=1))}"

    def q1_values(body: dict) -> list[str]:  # type: ignore[type-arg]
        return [p["value"] for p in body["points"] if p["period_end"] == "2026-03-31"]

    with api:
        v1_early = api.get(f"{base}&{before_k}").json()
    # the v2 rows exist, but no run has recorded v2 yet: readers still see the version in force
    assert q1_values(v1_early) == ["100"]

    async with factory() as session:
        session.add(
            NormalizationRunRow(
                issuer_id=issuer_id,
                started_at=NORMALIZED_AT + timedelta(days=1),
                finished_at=NORMALIZED_AT + timedelta(days=1),
                mapping_version=v2,
                parser_version="test",
                summary={},
            )
        )
        await session.commit()
        await apply_supersession(session, issuer_id)
        await session.commit()
    first_10q = await filing_id(factory, ACC_Q1)
    with api:
        v2_early = api.get(f"{base}&{before_k}").json()
        v2_latest = api.get(base).json()
        said = api.get(f"/api/v1/filings/{first_10q}/facts").json()
    # once v2 is the newest run, readers see v2 only: the early read no longer finds 100 at all
    assert q1_values(v2_early) == ["95"] and q1_values(v2_latest) == ["95"]
    [first_said] = [f for f in said["facts"] if f["metric"] == "revenue"]
    assert first_said["value"] == "95" and first_said["status"] == "NORMALIZED"
    assert first_said["knowledge_end"] is None  # in v2 nothing replaced it

    async with factory() as session:
        rows = (await session.execute(select(NormalizedFinancialFactRow))).scalars().all()
    old = [r for r in rows if r.mapping_version != v2]
    new = [r for r in rows if r.mapping_version == v2]
    assert len(new) == total and len(old) >= total  # nothing was deleted: v1 is still there
    # supersession stayed inside each version. v1: 100 replaced by 95 at the 10-K. v2: nothing.
    v1_q1 = {r.value: r for r in old if r.canonical_metric == "revenue" and r.period_end == q1_end}
    assert v1_q1[Decimal(100)].status == "SUPERSEDED"
    assert v1_q1[Decimal(100)].knowledge_end == v1_q1[Decimal(95)].knowledge_start
    assert v1_q1[Decimal(95)].status == "NORMALIZED" and v1_q1[Decimal(95)].knowledge_end is None
    assert all(r.status == "NORMALIZED" and r.knowledge_end is None for r in new)


async def filing_id(factory: Factory, accession: str) -> uuid.UUID:
    async with factory() as session:
        return (
            await session.execute(
                select(RegulatoryFiling.filing_id).where(
                    RegulatoryFiling.source_filing_id == accession
                )
            )
        ).scalar_one()


async def test_an_issuer_that_was_never_normalized_has_no_facts_to_read(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await load_world(factory, store)  # ingested but never normalized
    with api:
        body = api.get(f"/api/v1/issuers/{issuer_id}/metrics/revenue").json()
        overview = api.get(f"/api/v1/issuers/{issuer_id}/fundamentals").json()
    assert body["points"] == [] and overview["metrics"] == {}


# -- company events (M8.32, M8.52) -------------------------------------------------------------
async def test_every_filing_is_on_the_timeline_newest_first(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await load_world(factory, store)  # events appear at ingestion, no normalization
    with api:
        body = api.get(f"/api/v1/issuers/{issuer_id}/events").json()
    assert body["knowledge_mode"] == "latest" and body["total"] == 3
    assert [e["source_event_id"] for e in body["events"]] == [ACC_K, ACC_Q2, ACC_Q1]
    newest = body["events"][0]
    assert newest["source"] == "SEC" and newest["event_type"] == "REGULATORY_FILING"
    assert newest["title"] == "10-K filed" and newest["payload"]["form"] == "10-K"
    assert newest["occurred_at"] == iso(ACCEPTED[ACC_K])  # announced
    assert newest["observed_at"] == iso(K_KNOWN)  # first seen 30 seconds later
    assert newest["knowledge_start"] == iso(K_KNOWN)  # known from the later of the two
    assert newest["source_url"].endswith(f"{ACC_K}.htm")
    assert newest["supersedes_event_id"] is None


async def test_a_timeline_read_as_of_a_past_time_shows_only_what_was_knowable(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await load_world(factory, store)
    base = f"/api/v1/issuers/{issuer_id}/events"
    with api:
        before_k = api.get(f"{base}?as_of={iso(K_KNOWN - timedelta(seconds=1))}").json()
        accepted_not_seen = api.get(f"{base}?as_of={iso(ACCEPTED[ACC_K])}").json()
        at_k = api.get(f"{base}?as_of={iso(K_KNOWN)}").json()
        before_all = api.get(f"{base}?as_of={iso(ACCEPTED[ACC_Q1])}").json()
    assert [e["source_event_id"] for e in before_k["events"]] == [ACC_Q2, ACC_Q1]
    assert ACC_K not in json.dumps(before_k)  # not hinted at anywhere in the answer
    assert before_k["total"] == 2 and before_k["knowledge_mode"] == "point_in_time"
    # accepted by the regulator but not yet seen by us: not knowable
    assert [e["source_event_id"] for e in accepted_not_seen["events"]] == [ACC_Q2, ACC_Q1]
    assert [e["source_event_id"] for e in at_k["events"]][0] == ACC_K
    assert before_all["events"] == [] and before_all["total"] == 0


async def test_the_timeline_filters_and_pages(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await load_world(factory, store)
    base = f"/api/v1/issuers/{issuer_id}/events"
    with api:
        paged = api.get(f"{base}?limit=1&offset=1").json()
        ranged = api.get(f"{base}?from=2026-08-01&to=2026-08-31").json()
        edge = api.get(f"{base}?from=2027-02-20&to=2027-02-20").json()  # the whole UTC day
        other_source = api.get(f"{base}?source=KAP").json()
        other_type = api.get(f"{base}?event_type=NEWS").json()
        same_type = api.get(f"{base}?event_type=REGULATORY_FILING&source=SEC").json()
    assert [e["source_event_id"] for e in paged["events"]] == [ACC_Q2] and paged["total"] == 3
    assert [e["source_event_id"] for e in ranged["events"]] == [ACC_Q2]
    assert [e["source_event_id"] for e in edge["events"]] == [ACC_K]
    assert other_source["events"] == [] and other_type["events"] == []
    assert same_type["total"] == 3


async def test_syncing_again_changes_nothing_and_a_correction_never_moves_first_sight(
    factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await load_world(factory, store)
    async with factory() as session:
        again = await sync_filing_events(session, issuer_id)
        before = {
            e.source_event_id: e
            for e in (await session.execute(select(CompanyEventRow))).scalars().all()
        }
        snapshot = {k: (v.event_id, v.observed_at, v.created_at) for k, v in before.items()}
        await session.commit()
    assert (again.created, again.updated, again.unchanged) == (0, 0, 3)

    async with factory() as session:  # the regulator corrects the 10-K's metadata
        filing = (
            await session.execute(
                select(RegulatoryFiling).where(RegulatoryFiling.source_filing_id == ACC_K)
            )
        ).scalar_one()
        filing.items = "5.02"
        filing.first_observed_at = K_KNOWN + timedelta(days=1)  # even if a later pass saw it again
        filing.primary_document = "corrected.htm"
        filing.primary_document_url = (
            "https://www.sec.gov/Archives/edgar/data/320193/x/corrected.htm"
        )
        fixed = await sync_filing_events(session, issuer_id)
        await session.commit()
    assert (fixed.created, fixed.updated, fixed.unchanged) == (0, 1, 2)
    async with factory() as session:
        event = (
            await session.execute(
                select(CompanyEventRow).where(CompanyEventRow.source_event_id == ACC_K)
            )
        ).scalar_one()
    assert event.summary == "Items: 5.02" and event.source_url.endswith("corrected.htm")
    assert (event.event_id, event.observed_at, event.created_at) == snapshot[ACC_K]  # never moves


async def test_an_event_attaches_to_an_instrument_only_when_there_is_exactly_one(
    factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await load_world(factory, store)
    async with factory() as session:
        venue = Venue(
            mic="XNAS",
            name="NASDAQ",
            country_code="US",
            lifecycle_status="ACTIVE",
            source_id="t",
            source_observed_at=NORMALIZED_AT,
        )
        session.add(venue)
        await session.flush()
        ids = [uuid.uuid4(), uuid.uuid4()]
        for i, instrument_id in enumerate(ids):
            session.add(
                Instrument(
                    instrument_id=instrument_id,
                    instrument_type=InstrumentType.EQUITY_COMMON.value,
                    display_symbol=f"CTSO{i}",
                    display_name="Contoso",
                    primary_venue_id=venue.venue_id,
                    lifecycle_status=LifecycleStatus.ACTIVE.value,
                    classification_source="t",
                    classification_confidence=Decimal("1"),
                )
            )
        await session.flush()
        session.add(
            IssuerInstrumentLink(
                issuer_id=issuer_id,
                instrument_id=ids[0],
                relationship_type=RelationshipType.ISSUER.value,
            )
        )
        await session.flush()
        await sync_filing_events(session, issuer_id)
        one = {e.instrument_id for e in (await session.execute(select(CompanyEventRow))).scalars()}
        session.add(
            IssuerInstrumentLink(
                issuer_id=issuer_id,
                instrument_id=ids[1],
                relationship_type=RelationshipType.ISSUER.value,
            )
        )
        await session.flush()
        await sync_filing_events(session, issuer_id)
        two = {e.instrument_id for e in (await session.execute(select(CompanyEventRow))).scalars()}
        await session.commit()
    assert one == {ids[0]}  # exactly one instrument: the event is about it
    assert two == {None}  # now there is no honest choice, so it attaches to the issuer only


async def test_event_routes_refuse_bad_input_and_need_the_owner(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    issuer_id = await load_world(factory, store)
    base = f"/api/v1/issuers/{issuer_id}/events"
    with api:
        assert api.get(f"/api/v1/issuers/{uuid.uuid4()}/events").status_code == 404
        assert api.get(f"{base}?as_of=2026-09-01T00:00:00").status_code == 422
        assert api.get(f"{base}?from=2027-01-01&to=2026-01-01").status_code == 422
        assert api.get(f"{base}?knowledge_mode=latest&as_of={iso(K_KNOWN)}").status_code == 422
        assert api.get(f"{base}?knowledge_mode=point_in_time").status_code == 422
        api.cookies.clear()
        assert api.get(base).status_code == 401


# -- filing comparison (M8.33, M8.34) -----------------------------------------------------------
async def diff(api: TestClient, current: uuid.UUID, previous: uuid.UUID, mode: str | None = None):  # type: ignore[no-untyped-def]
    query = f"against={previous}" + (f"&mode={mode}" if mode else "")
    return api.get(f"/api/v1/filings/{current}/diff?{query}")


async def test_a_restatement_shows_up_as_a_change_with_its_context(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await world(factory, store)
    k, q1 = await filing_id(factory, ACC_K), await filing_id(factory, ACC_Q1)
    with api:
        response = await diff(api, k, q1)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "FILING_VS_PREVIOUS_VERSION"
    assert body["current"]["accession"] == ACC_K and body["previous"]["accession"] == ACC_Q1
    assert body["summary"] == {"changed": 1, "unchanged": 0, "added": 0, "removed": 0}
    [line] = body["lines"]
    assert line["metric"] == "revenue" and line["change"] == "CHANGED"
    assert (line["current"]["value"], line["previous"]["value"]) == ("95", "100")
    assert (line["absolute_change"], line["percent_change"]) == ("-5", "-5")
    assert line["current"]["concept"] == "us-gaap:Revenues" == line["previous"]["concept"]
    assert not line["unit_changed"] and not line["concept_changed"]
    assert not line["custom_standard_changed"] and not line["period_length_changed"]
    assert body["warnings"] == []
    assert "Narrative and document changes are not compared" in body["note"]


async def test_the_other_direction_reads_as_the_opposite_change(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await world(factory, store)
    k, q1 = await filing_id(factory, ACC_K), await filing_id(factory, ACC_Q1)
    with api:
        [line] = (await diff(api, q1, k)).json()["lines"]
    assert (line["absolute_change"], line["percent_change"]) == ("5", "5.263158")


async def test_facts_in_only_one_filing_are_added_or_removed(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await world(factory, store)
    q2, q1 = await filing_id(factory, ACC_Q2), await filing_id(factory, ACC_Q1)
    with api:
        body = (await diff(api, q2, q1)).json()
    by_change: dict[str, list[str]] = {}
    for line in body["lines"]:
        by_change.setdefault(line["change"], []).append(line["metric"])
    # the Q2 filing adds the six-month total, a derived Q2, and assets; it carries no Q1 revenue
    assert sorted(by_change["ADDED"]) == ["revenue", "revenue", "total_assets"]
    assert by_change["REMOVED"] == ["revenue"]
    assert body["summary"]["added"] == 3 and body["summary"]["removed"] == 1
    derived = [
        line for line in body["lines"] if line["current"] and line["current"]["origin"] == "DERIVED"
    ]
    assert [d["current"]["value"] for d in derived] == ["110"]  # filed and derived stay apart
    assert derived[0]["current"]["concept"] is None


async def test_period_over_period_sets_each_filings_reporting_period_against_the_other(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await world(factory, store)
    q2, q1 = await filing_id(factory, ACC_Q2), await filing_id(factory, ACC_Q1)
    with api:
        body = (await diff(api, q2, q1, "period_over_period")).json()
    assert body["mode"] == "PERIOD_OVER_PERIOD"
    paired = [line for line in body["lines"] if line["previous"] is not None]
    [revenue] = paired
    # the Q2 filing's headline revenue is the six-month total: setting it against Q1's quarter is
    # flagged as a change of period length rather than presented as a plain delta
    assert revenue["current"]["period_semantics"] == "YTD_2Q"
    assert revenue["previous"]["period_semantics"] == "QUARTER_ONLY"
    assert revenue["period_length_changed"] is True
    assert revenue["absolute_change"] == "110"


async def test_year_over_year_warns_when_the_filings_are_not_a_year_apart(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await world(factory, store)
    q2, q1 = await filing_id(factory, ACC_Q2), await filing_id(factory, ACC_Q1)
    with api:
        body = (await diff(api, q2, q1, "year_over_year")).json()
    assert any("not about a year" in w for w in body["warnings"])


async def test_a_unit_change_is_never_presented_as_a_delta(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await world(factory, store)
    k, q1 = await filing_id(factory, ACC_K), await filing_id(factory, ACC_Q1)
    async with factory() as session:  # the earlier filing reported revenue in euros
        row = (
            await session.execute(
                select(NormalizedFinancialFactRow).where(
                    NormalizedFinancialFactRow.filing_id == q1,
                    NormalizedFinancialFactRow.canonical_metric == "revenue",
                )
            )
        ).scalar_one()
        row.unit = "EUR"
        await session.commit()
    with api:
        body = (await diff(api, k, q1)).json()
    [line] = body["lines"]
    assert line["unit_changed"] is True and line["change"] == "CHANGED"
    assert line["absolute_change"] is None and line["percent_change"] is None
    assert "UNIT_CHANGED_NO_COMPARISON" in line["flags"]
    assert any("changed unit" in w for w in body["warnings"])


async def test_diff_routes_refuse_what_cannot_be_compared(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await world(factory, store)
    k, q1 = await filing_id(factory, ACC_K), await filing_id(factory, ACC_Q1)
    other_issuer = await ttm_world(factory, store)
    async with factory() as session:
        foreign = (
            (
                await session.execute(
                    select(RegulatoryFiling.filing_id).where(
                        RegulatoryFiling.issuer_id == other_issuer
                    )
                )
            )
            .scalars()
            .first()
        )
    assert foreign is not None
    with api:
        assert (await diff(api, k, k)).status_code == 422  # itself
        assert (await diff(api, k, uuid.uuid4())).status_code == 404
        assert (await diff(api, uuid.uuid4(), q1)).status_code == 404
        different = await diff(api, k, foreign)
        assert different.status_code == 422 and "same issuer" in different.text
        amendment = await diff(api, k, q1, "amendment_diff")  # the 10-K is not an amendment
        assert (
            amendment.status_code == 422
            and "needs the current filing to be an amendment" in amendment.text
        )
        assert api.get(f"/api/v1/filings/{k}/diff").status_code == 422  # `against` is required
        assert api.get(f"/api/v1/filings/{k}/diff?against={q1}&mode=nonsense").status_code == 422
        api.cookies.clear()
        assert (await diff(api, k, q1)).status_code == 401


async def test_an_amendment_is_compared_with_its_original_without_replacing_it(
    api: TestClient, factory: Factory, store: RawArtifactStore
) -> None:
    await world(factory, store)
    k, q1 = await filing_id(factory, ACC_K), await filing_id(factory, ACC_Q1)
    async with factory() as session:  # treat the later filing as an amendment of the first
        filing = await session.get(RegulatoryFiling, k)
        assert filing is not None
        filing.form_type = "10-K/A"
        await session.commit()
    with api:
        body = (await diff(api, k, q1, "amendment_diff")).json()
        history = api.get(f"/api/v1/issuers/{body['current']['issuer_id']}/filings").json()
    assert body["mode"] == "AMENDMENT_DIFF" and body["current"]["is_amendment"] is True
    assert body["previous"]["is_amendment"] is False
    assert body["summary"]["changed"] == 1
    # the amendment never replaces the original in the filing history
    assert {f["accession"] for f in history["filings"]} >= {ACC_K, ACC_Q1}
