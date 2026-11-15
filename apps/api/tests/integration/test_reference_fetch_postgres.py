"""ECB/Treasury reference-data fetch job against a mocked transport + the real database
(M4.30, M4.31, M4.122). No real network: ``httpx.MockTransport`` stands in for the exchange,
with response bytes trimmed from REAL captures taken 2026-10-10 (see
``docs/evidence/M04-gate.md``) so the shape is proven, not guessed.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import httpx
import pytest
from sqlalchemy import select

from tests.integration.conftest import Factory
from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
from trading_platform.data_sources.registry import ProviderRegistry, ProviderRegistryEntry
from trading_platform.instruments.models import Instrument  # noqa: F401 - registers the FK target
from trading_platform.marketdata.db_models import ReferenceObservation, ReferenceSeries
from trading_platform.marketdata.reference_fetch import refresh_ecb, refresh_treasury

NOW = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)

# Trimmed from a real `GET .../data/EXR/D..EUR.SP00.A?format=csvdata` response (2026-10-10).
REAL_ECB_CSV = (
    b"KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE,OBS_STATUS\n"
    b"EXR.D.AUD.EUR.SP00.A,D,AUD,EUR,SP00,A,2026-10-09,1.6052,A\n"
    b"EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2026-10-09,1.1403,A\n"
    b"EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2026-10-08,1.1378,A\n"
)

# Trimmed from a real `GET .../daily-treasury-rates.csv/2026/all` response (2026-10-10).
REAL_TREASURY_CSV = (
    b'Date,"1 Mo","1.5 Month","2 Mo","3 Mo","4 Mo","6 Mo","1 Yr","2 Yr","3 Yr",'
    b'"5 Yr","7 Yr","10 Yr","20 Yr","30 Yr"\n'
    b"10/09/2026,4.13,4.13,4.13,4.25,4.29,4.32,4.47,4.80,4.89,5.02,5.13,5.24,5.65,5.60\n"
    b"10/08/2026,4.14,4.14,4.13,4.23,4.29,4.30,4.44,4.75,4.85,4.99,5.11,5.22,5.64,5.60\n"
)


def _registry() -> ProviderRegistry:
    return ProviderRegistry.from_entries(
        [
            ProviderRegistryEntry(
                id="ecb",
                name="ECB Data Portal",
                asset_classes=["fx"],
                data_types=["macro_observation"],
                cost_tier="free",
                trust_class="TIER_A_PRIMARY_OFFICIAL",
                auth_type="none",
                base_urls={"rest": "https://data-api.ecb.europa.eu/service"},
                production_allowed_for_this_project=True,
                external_redistribution_allowed=True,
            ),
            ProviderRegistryEntry(
                id="us_treasury",
                name="US Treasury daily par yield curve",
                asset_classes=["rates"],
                data_types=["yield_curve"],
                cost_tier="free",
                trust_class="TIER_A_PRIMARY_OFFICIAL",
                auth_type="none",
                base_urls={"csv": "https://home.treasury.gov"},
                production_allowed_for_this_project=True,
                external_redistribution_allowed=True,
            ),
        ]
    )


def _fetcher(handler: object) -> HttpDirectoryFetcher:
    return HttpDirectoryFetcher(
        allowed_hosts={"data-api.ecb.europa.eu", "home.treasury.gov"},
        user_agent="test-agent/0.1",
        transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
    )


async def test_refresh_ecb_parses_and_persists_the_real_response_shape(factory: Factory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "data-api.ecb.europa.eu"
        assert "format=csvdata" in str(request.url)
        return httpx.Response(200, content=REAL_ECB_CSV)

    async with _fetcher(handler) as fetcher, factory() as session:
        report = await refresh_ecb(session, fetcher, _registry(), now=NOW)
        await session.commit()

    assert report.error is None and report.fetched is True
    assert (report.total_rows, report.unparsable) == (3, 0)
    assert report.write is not None and (report.write.new, report.write.revised) == (3, 0)

    async with factory() as session:
        series = (
            (
                await session.execute(
                    select(ReferenceSeries.series_key).order_by(ReferenceSeries.series_key)
                )
            )
            .scalars()
            .all()
        )
        assert series == ["EUR_AUD", "EUR_USD"]
        observations = (await session.execute(select(ReferenceObservation))).scalars().all()
        dates_and_values = sorted((o.observation_date, str(o.value)) for o in observations)
        assert dates_and_values == [
            (date(2026, 10, 8), "1.1378"),
            (date(2026, 10, 9), "1.1403"),
            (date(2026, 10, 9), "1.6052"),
        ]


async def test_refresh_treasury_parses_and_persists_the_real_response_shape(
    factory: Factory,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "home.treasury.gov"
        return httpx.Response(200, content=REAL_TREASURY_CSV)

    async with _fetcher(handler) as fetcher, factory() as session:
        report = await refresh_treasury(session, fetcher, _registry(), now=NOW, year=2026)
        await session.commit()

    assert report.error is None
    assert report.total_rows == 2  # 2 dated rows
    assert report.write is not None and report.write.new == 2 * 13  # 13 recognized tenors each

    async with factory() as session:
        count = len(
            (
                await session.execute(
                    select(ReferenceObservation).where(
                        ReferenceObservation.provider_id == "us_treasury"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert count == 26


async def test_rerunning_refresh_is_idempotent_and_a_changed_value_adds_a_revision(
    factory: Factory,
) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        # the second call reports a revised USD rate for the same date
        body = REAL_ECB_CSV if calls["n"] == 1 else REAL_ECB_CSV.replace(b"1.1403", b"1.1500")
        return httpx.Response(200, content=body)

    registry = _registry()
    async with _fetcher(handler) as fetcher, factory() as session:
        first = await refresh_ecb(session, fetcher, registry, now=NOW)
        await session.commit()
    async with _fetcher(handler) as fetcher, factory() as session:
        second = await refresh_ecb(session, fetcher, registry, now=NOW)
        await session.commit()

    assert first.write is not None and (first.write.new, first.write.revised) == (3, 0)
    assert second.write is not None
    assert (second.write.new, second.write.revised, second.write.unchanged) == (0, 1, 2)


async def test_a_transport_failure_is_reported_as_an_error_not_raised(factory: Factory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    async with _fetcher(handler) as fetcher, factory() as session:
        report = await refresh_ecb(session, fetcher, _registry(), now=NOW)

    assert report.error is not None and "503" in report.error
    assert report.write is None


@pytest.mark.parametrize(
    ("provider_id", "key", "url"),
    [
        ("ecb", "rest", "https://data-api.ecb.europa.eu/service"),
        ("us_treasury", "csv", "https://home.treasury.gov"),
    ],
)
def test_registry_host_reads_the_real_registered_base_url(
    provider_id: str, key: str, url: str
) -> None:
    from trading_platform.marketdata.reference_fetch import registry_host

    assert registry_host(_registry(), provider_id, key) == httpx.URL(url).host
