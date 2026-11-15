"""M0-AT-001..M0-AT-010 — spec/milestones/M00.md M0.45 acceptance tests.

Source: M0.45 (no task packet — see docs/PROGRESS.md's gap map).
Exercises the actual built adapters end-to-end against their fixtures,
rather than re-testing unit-level details already covered elsewhere.
"""

import json
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest

from trading_platform.data_sources.config_loader import load_registry_from_yaml
from trading_platform.data_sources.provenance import wrap_with_provenance
from trading_platform.data_sources.providers.alpaca.client import AlpacaMarketDataProvider
from trading_platform.data_sources.providers.alpaca.rest import AlpacaRestClient
from trading_platform.data_sources.providers.alpaca.websocket import (
    EventDeduplicator,
    SubscriptionState,
    build_subscribe_message,
    next_reconnect_delay,
)
from trading_platform.data_sources.providers.coinbase.websocket import SequenceGapDetector
from trading_platform.data_sources.providers.ecb.client import EcbFxProvider
from trading_platform.data_sources.providers.ecb.rest import EcbRestClient
from trading_platform.data_sources.providers.fred.client import FredMacroDataProvider
from trading_platform.data_sources.providers.fred.rest import FredRestClient
from trading_platform.data_sources.providers.gdelt.client import GdeltNewsProvider
from trading_platform.data_sources.providers.gdelt.rest import GdeltRestClient
from trading_platform.data_sources.providers.manual_import.csv_provider import load_ohlcv_v1_csv
from trading_platform.data_sources.providers.manual_import.manifest import ImportManifest
from trading_platform.data_sources.providers.manual_import.workflow import accept_import
from trading_platform.data_sources.providers.sec.client import SecEdgarProvider
from trading_platform.data_sources.registry import (
    DataRequest,
    NoUsableProviderError,
    select_provider,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "data"
REPO_CONFIG_PATH = Path(__file__).resolve().parents[4] / "config" / "data_sources.yaml"


def _load(provider: str, name: str) -> dict:
    return json.loads((FIXTURES / provider / name).read_text(encoding="utf-8"))


def _sec_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/files/company_tickers.json":
        return httpx.Response(200, json=_load("sec", "company_tickers.json"))
    if request.url.path == "/submissions/CIK0000320193.json":
        return httpx.Response(200, json=_load("sec", "aapl_submissions.json"))
    raise AssertionError(f"unexpected SEC request: {request.url}")


def test_m0_at_001_sec_ticker_resolution() -> None:
    with SecEdgarProvider(
        app_name="TradingResearchPlatform",
        contact_email="contact@example.com",
        transport=httpx.MockTransport(_sec_handler),
    ) as provider:
        cik = provider.cik_for_ticker("AAPL")

    assert cik == "0000320193"  # valid CIK returned
    assert cik != "AAPL"  # never the bare ticker (M0.6.1)


def test_m0_at_002_sec_filing_download() -> None:
    with SecEdgarProvider(
        app_name="TradingResearchPlatform",
        contact_email="contact@example.com",
        transport=httpx.MockTransport(_sec_handler),
    ) as provider:
        filings = provider.get_filings(320193)

    assert len(filings) >= 1
    latest = filings[0]
    assert latest.accession_number  # accession number present
    assert latest.filed_at is not None  # filed timestamp present
    assert latest.source == "sec_edgar"  # provenance stored


def test_m0_at_003_alpaca_historical_chart_data() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        page_token = request.url.params.get("page_token")
        return httpx.Response(
            200,
            json=_load(
                "alpaca",
                "aapl_1m_bars_page1.json" if page_token is None else "aapl_1m_bars_page2.json",
            ),
        )

    fixed_now = datetime(2026, 9, 10, 14, 0, tzinfo=UTC)
    rest_client = AlpacaRestClient(
        "key", "secret", transport=httpx.MockTransport(handler), now=lambda: fixed_now
    )
    with AlpacaMarketDataProvider("key", "secret", rest_client=rest_client) as provider:
        bars = provider.get_bars(
            "US:NASDAQ:AAPL",
            "AAPL",
            "5Min",
            datetime(2026, 9, 10, 13, 30, tzinfo=UTC),
            datetime(2026, 9, 10, 13, 33, tzinfo=UTC),
        )

    bar_starts = [b.bar_start for b in bars]
    assert len(bar_starts) == len(set(bar_starts))  # no duplicated timestamps
    assert all(b.source == "alpaca_iex" for b in bars)  # provider=alpaca_iex

    registry = load_registry_from_yaml(REPO_CONFIG_PATH)
    response = wrap_with_provenance(
        bars, provider_entry=registry.get("alpaca_iex"), retrieved_at=fixed_now, coverage="IEX_ONLY"
    )
    assert response.provenance.coverage == "IEX_ONLY"  # coverage=IEX_ONLY


def test_m0_at_004_alpaca_websocket_reconnect_and_resubscribe() -> None:
    # authenticate -> (auth headers are tested in providers/alpaca/test_auth.py)
    # subscribe AAPL
    state = SubscriptionState()
    state.subscribe(trades=["AAPL"])
    assert build_subscribe_message(trades=["AAPL"]) == {"action": "subscribe", "trades": ["AAPL"]}

    # receive event, normalize -> dedup makes "receive" idempotent under redelivery
    dedup = EventDeduplicator()
    assert dedup.is_duplicate("trade", "AAPL", "t1") is False  # first receipt: normalize it
    assert dedup.is_duplicate("trade", "AAPL", "t1") is True  # redelivered: not renormalized

    # disconnect -> reconnect (with backoff) -> resubscribe
    delay = next_reconnect_delay(0, jitter=lambda: 0.0)
    assert delay == 0.0  # first reconnect attempt is immediate
    resubscribe_msg = state.resubscribe_message()  # resubscribe after reconnect
    assert resubscribe_msg["trades"] == ["AAPL"]


def test_m0_at_005_fred_vintage_safe_observation() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_load("fred", "cpi_observations.json"))

    rest_client = FredRestClient("fake-key", transport=httpx.MockTransport(handler))
    with FredMacroDataProvider("fake-key", rest_client=rest_client) as provider:
        observations = provider.get_point_in_time_observations(
            "CPIAUCSL", unit="Index", as_of=date(2026, 9, 10)
        )

    assert all(o.vintage_start is not None and o.vintage_end is not None for o in observations)
    reconstructed = next(o for o in observations if o.observation_date == date(2026, 6, 1))
    assert reconstructed.value == 314.121  # the vintage as known as of the query date


def test_m0_at_006_ecb_fx() -> None:
    payload = _load("ecb", "multi_currency_sdmx.json")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    rest_client = EcbRestClient(transport=httpx.MockTransport(handler))
    with EcbFxProvider(rest_client=rest_client) as provider:
        observations = provider.get_daily_fx(["USD"], retrieved_at=date(2026, 9, 13))

    usd_observations = [o for o in observations if o.series_id == "ECB_FX_USD_EUR"]
    assert len(usd_observations) >= 1
    assert all(o.value is not None for o in usd_observations)  # normalized value
    assert all(o.observation_date is not None for o in usd_observations)  # normalized date
    assert all(o.source == "ecb" for o in usd_observations)  # normalized source


def test_m0_at_007_coinbase_websocket_gap_detection() -> None:
    detector = SequenceGapDetector()
    detector.observe("BTC-USD", 100)

    result = detector.observe("BTC-USD", 105)  # inject missing sequence (101-104 skipped)
    assert result == "GAP"  # adapter marks state invalid

    # triggers snapshot/resync path: caller must reset before trusting the stream again
    detector.reset("BTC-USD")
    assert detector.observe("BTC-USD", 9999) == "OK"  # resumes cleanly post-resync


def test_m0_at_008_gdelt_news_query() -> None:
    payload = _load("gdelt", "apple_articles.json")

    def handler(request: httpx.Request) -> httpx.Response:
        assert "Apple" in request.url.params["query"] or "AAPL" in request.url.params["query"]
        return httpx.Response(200, json=payload)

    rest_client = GdeltRestClient(transport=httpx.MockTransport(handler))
    with GdeltNewsProvider(rest_client=rest_client) as provider:
        items = provider.search_articles('"Apple" OR "AAPL"')

    assert all(i.headline and i.source_url for i in items)  # article metadata stored
    assert all(i.first_seen_at is not None for i in items)  # first_seen_at stored
    # duplicates clustered: dedup already applied inside search_articles (M0.19.5)
    event_ids = [i.event_id for i in items]
    assert len(event_ids) == len(set(event_ids))


def test_m0_at_009_turkish_no_free_source_behavior() -> None:
    registry = load_registry_from_yaml(REPO_CONFIG_PATH)
    request = DataRequest(asset_class="tr_equity", data_type="realtime_consolidated_feed")

    # NoUsableProvider: nothing in the registry claims a real-time consolidated BIST
    # feed — there is no scraper to silently fall back to (none exists in the codebase;
    # borsa_istanbul_public only ever claims data_type "bar", 15-minute delayed, disabled).
    with pytest.raises(NoUsableProviderError):
        select_provider(registry, request, trust_rank={})


def test_m0_at_010_manual_bist_import(tmp_path: Path) -> None:
    manifest = ImportManifest(
        provider="manual_csv",
        source_name="BorsaIstanbulUserDownload",
        asset_class="equity",
        market="BIST",
        schema="ohlcv_v1",  # schema validated
        symbol="THYAO",
        currency="TRY",
        adjustment="RAW",
        timezone="Europe/Istanbul",  # timezone assigned
        first_row_date=date(2026, 9, 9),
        last_row_date=date(2026, 9, 10),
    )
    csv_fixture = FIXTURES / "manual_import" / "bist_daily_bars.csv"

    bars = load_ohlcv_v1_csv(  # CSV accepted, bars normalized
        csv_fixture, manifest, instrument_id="TR:BIST:THYAO", received_at=datetime.now(UTC)
    )
    assert len(bars) == 2
    assert all(b.instrument_id == "TR:BIST:THYAO" for b in bars)  # instrument mapped

    # manifest saved: move the (copied) data + a manifest file together via the real workflow
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    data_file = inbox / "bist_daily_bars.csv"
    data_file.write_text(csv_fixture.read_text(encoding="utf-8"), encoding="utf-8")
    manifest_file = inbox / "bist_daily_bars.manifest.yaml"
    manifest_file.write_text("provider: manual_csv\n", encoding="utf-8")

    moved_data, moved_manifest = accept_import(
        data_file, manifest_file, accepted_dir=tmp_path / "accepted"
    )
    assert moved_manifest.exists()  # manifest saved
    assert moved_data.exists()
