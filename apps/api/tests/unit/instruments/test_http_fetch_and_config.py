"""HTTP acquisition (mock transport only — no live network) and config loading (M3.7)."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from trading_platform.data_sources.directory_fetch import (
    FetchedBody,
    FetchError,
    HttpDirectoryFetcher,
    NotModified,
    filename_from_url,
)
from trading_platform.instruments.config import (
    InstrumentMasterConfig,
    load_instrument_master_config,
)
from trading_platform.instruments.sources.us_listed import DEFAULT_OTHER_LISTED_MIC, NASDAQ_MIC

CONFIG_PATH = Path(__file__).resolve().parents[5] / "config" / "instrument_master.yaml"
HOST = "www.nasdaqtrader.com"
URL = f"https://{HOST}/dynamic/SymDir/nasdaqlisted.txt"


def _fetcher(handler, **kw) -> tuple[HttpDirectoryFetcher, list[httpx.Request]]:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    fetcher = HttpDirectoryFetcher(
        allowed_hosts=[HOST],
        user_agent="test-agent",
        transport=httpx.MockTransport(wrapped),
        **kw,
    )
    return fetcher, seen


async def test_success_returns_a_raw_snapshot_with_validators() -> None:
    fetcher, seen = _fetcher(
        lambda r: httpx.Response(
            200, content=b"hello", headers={"ETag": '"v1"', "Last-Modified": "x"}
        )
    )
    result = await fetcher.fetch(URL)
    assert isinstance(result, FetchedBody)
    assert (result.content, result.etag, result.last_modified) == (b"hello", '"v1"', "x")
    assert filename_from_url(result.url) == "nasdaqlisted.txt"
    assert seen[0].headers["user-agent"] == "test-agent"


async def test_conditional_headers_and_304() -> None:
    fetcher, seen = _fetcher(lambda r: httpx.Response(304))
    result = await fetcher.fetch(URL, previous_etag='"v1"', previous_last_modified="Mon")
    assert isinstance(result, NotModified)
    assert seen[0].headers["if-none-match"] == '"v1"'
    assert seen[0].headers["if-modified-since"] == "Mon"


async def test_per_call_user_agent_overrides_the_default() -> None:
    fetcher, seen = _fetcher(lambda r: httpx.Response(200, content=b"x"))
    await fetcher.fetch(URL, user_agent="App contact@example.com")
    assert seen[0].headers["user-agent"] == "App contact@example.com"


@pytest.mark.parametrize(
    "url",
    [
        "http://www.nasdaqtrader.com/x.txt",
        "https://evil.example/x.txt",
        "ftp://www.nasdaqtrader.com/x",
    ],
)
async def test_non_https_or_unlisted_hosts_are_refused_without_a_request(url: str) -> None:
    fetcher, seen = _fetcher(lambda r: httpx.Response(200, content=b"x"))
    with pytest.raises(FetchError):
        await fetcher.fetch(url)
    assert seen == []


async def test_redirects_are_followed_only_to_allowed_hosts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/a":
            return httpx.Response(302, headers={"Location": "/b"})
        return httpx.Response(200, content=b"final")

    fetcher, seen = _fetcher(handler)
    result = await fetcher.fetch(f"https://{HOST}/a")
    assert isinstance(result, FetchedBody) and result.content == b"final" and len(seen) == 2

    hijack, seen2 = _fetcher(
        lambda r: httpx.Response(302, headers={"Location": "https://evil.example/x"})
    )
    with pytest.raises(FetchError):
        await hijack.fetch(URL)
    assert len(seen2) == 1  # the evil host was never contacted


async def test_redirect_loops_and_bad_redirects_are_bounded() -> None:
    loop, seen = _fetcher(lambda r: httpx.Response(302, headers={"Location": "/again"}))
    with pytest.raises(FetchError, match="too many redirects"):
        await loop.fetch(URL)
    assert len(seen) == 4
    missing, _ = _fetcher(lambda r: httpx.Response(302))
    with pytest.raises(FetchError):
        await missing.fetch(URL)


@pytest.mark.parametrize("status", [403, 404, 429, 500, 503])
async def test_error_statuses_raise(status: int) -> None:
    fetcher, _ = _fetcher(lambda r: httpx.Response(status, content=b"nope"))
    with pytest.raises(FetchError, match=str(status)):
        await fetcher.fetch(URL)


async def test_size_limit_applies_to_declared_and_streamed_bodies() -> None:
    declared, _ = _fetcher(
        lambda r: httpx.Response(200, content=b"x" * 10, headers={"Content-Length": "999"}),
        max_bytes=100,
    )
    with pytest.raises(FetchError, match="size limit"):
        await declared.fetch(URL)
    streamed, _ = _fetcher(lambda r: httpx.Response(200, content=b"x" * 500), max_bytes=100)
    with pytest.raises(FetchError, match="size limit"):
        await streamed.fetch(URL)


async def test_network_failures_become_safe_errors() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("secret internal detail", request=request)

    fetcher, _ = _fetcher(boom)
    with pytest.raises(FetchError) as caught:
        await fetcher.fetch(URL)
    assert "secret internal detail" not in str(caught.value)


@pytest.mark.parametrize(
    ("url", "name"),
    [
        (f"https://{HOST}/a/b.txt", "b.txt"),
        (f"https://{HOST}/", "download"),
        (f"https://{HOST}", "download"),
    ],
)
def test_filename_from_url(url: str, name: str) -> None:
    assert filename_from_url(url) == name


async def test_an_html_challenge_page_is_returned_as_raw_evidence_for_the_gates() -> None:
    body = b"<!DOCTYPE html><html><body>verify you are human</body></html>"
    fetcher, _ = _fetcher(lambda r: httpx.Response(200, content=body))
    result = await fetcher.fetch(URL)
    assert isinstance(result, FetchedBody) and result.content == body


def test_shipped_config_loads_and_matches_the_code_defaults() -> None:
    config = load_instrument_master_config(CONFIG_PATH)
    assert isinstance(config, InstrumentMasterConfig)
    assert config.nasdaq_trader.other_listed_exchange_to_mic == dict(DEFAULT_OTHER_LISTED_MIC)
    assert config.nasdaq_trader.nasdaq_listed_mic == NASDAQ_MIC
    thresholds = config.thresholds()
    assert (thresholds.max_record_count_drop, thresholds.max_unparsable_ratio) == (0.20, 0.05)
    assert set(config.sources) == {
        "coinbase_public_products",
        "ecb_fx_reference_series",
        "iso_mic",
        "treasury_auctions",
        "nasdaq_listed",
        "nasdaq_other_listed",
        "nasdaq_mfunds",  # restricted to LOCAL_PERSONAL; its file is not published
        "sec_company_tickers_exchange",
    }
    assert config.allowed_hosts() == {
        "api.coinbase.com",
        "api.fiscaldata.treasury.gov",
        "data-api.ecb.europa.eu",
        "www.iso20022.org",
        "www.nasdaqtrader.com",
        "www.sec.gov",
    }


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d["anomaly_gates"].update(max_record_count_drop=0),
        lambda d: d["anomaly_gates"].update(surprise=1),
        lambda d: d["sources"]["nasdaq_listed"].update(default_url="http://x.example/a"),
        lambda d: d["nasdaq_trader"]["other_listed_exchange_to_mic"].update(N="xnys"),
        lambda d: d.pop("sources"),
    ],
)
def test_invalid_config_is_rejected(mutation, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    import yaml

    document = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    mutation(document)
    path = tmp_path / "bad.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(ValueError):
        load_instrument_master_config(path)


def test_unreadable_config_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="cannot read"):
        load_instrument_master_config(tmp_path / "missing.yaml")


def test_the_nasdaq_funds_source_is_allowed_only_in_the_local_personal_mode() -> None:
    source = load_instrument_master_config(CONFIG_PATH).sources["nasdaq_mfunds"]
    assert source.allowed_deployment_modes == ["LOCAL_PERSONAL"]
    assert source.allowed_in("LOCAL_PERSONAL") is True
    assert source.allowed_in("PUBLIC") is False
    assert "non-commercial" in source.rights_note


def test_a_source_with_no_mode_list_runs_in_every_mode() -> None:
    source = load_instrument_master_config(CONFIG_PATH).sources["nasdaq_listed"]
    assert source.allowed_deployment_modes is None
    assert source.allowed_in("LOCAL_PERSONAL") and source.allowed_in("PUBLIC")


@pytest.mark.parametrize("modes", [[], ["DEMO"], ["LOCAL_PERSONAL", "public"]])
def test_an_unknown_or_empty_mode_list_is_rejected(modes: list[str]) -> None:
    from pydantic import ValidationError

    from trading_platform.instruments.config import SourceConfig

    document = load_instrument_master_config(CONFIG_PATH).sources["nasdaq_listed"].model_dump()
    document["allowed_deployment_modes"] = modes
    with pytest.raises(ValidationError):
        SourceConfig.model_validate(document)
