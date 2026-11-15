"""M0.46: 'Unknown provider response field -> Store raw payload, fail
mapper test, do not guess.' Proves `RawProviderModel`'s extra="forbid"
actually enforces this for a representative sample of raw provider
models, not just that existing fixtures still pass."""

import pytest
from pydantic import ValidationError

from trading_platform.data_sources.providers.alpaca.models import AlpacaRawBar
from trading_platform.data_sources.providers.bls.models import BlsResponse
from trading_platform.data_sources.providers.coinbase.models import CoinbaseCandle
from trading_platform.data_sources.providers.frankfurter.models import FrankfurterRate
from trading_platform.data_sources.providers.fred.models import FredRawObservation
from trading_platform.data_sources.providers.gdelt.models import GdeltArticle


def test_alpaca_raw_bar_rejects_an_unmodeled_field() -> None:
    with pytest.raises(ValidationError):
        AlpacaRawBar(t="2026-09-10T13:30:00Z", o=1, h=1, l=1, c=1, v=1, a_brand_new_field=True)


def test_coinbase_candle_rejects_an_unmodeled_field() -> None:
    with pytest.raises(ValidationError):
        CoinbaseCandle(
            start="1", low="1", high="1", open="1", close="1", volume="1", extra_field="x"
        )


def test_gdelt_article_rejects_an_unmodeled_field() -> None:
    with pytest.raises(ValidationError):
        GdeltArticle(
            url="https://example.com",
            title="t",
            seendate="20260101T000000Z",
            domain="example.com",
            language="English",
            new_upstream_field="x",
        )


def test_fred_observation_rejects_an_unmodeled_field() -> None:
    with pytest.raises(ValidationError):
        FredRawObservation(
            realtime_start="2026-09-10",
            realtime_end="2026-09-10",
            date="2026-09-10",
            value="1.0",
            surprise_new_field="x",
        )


def test_frankfurter_rate_rejects_an_unmodeled_field() -> None:
    with pytest.raises(ValidationError):
        FrankfurterRate(date="2026-09-10", base="USD", quote="EUR", rate=1.0, unexpected="x")


def test_bls_response_rejects_an_unmodeled_top_level_field() -> None:
    with pytest.raises(ValidationError):
        BlsResponse(status="REQUEST_SUCCEEDED", surprising_new_field="x")


def test_bls_response_still_accepts_the_documented_response_time_field() -> None:
    """Regression check for the real bug this task caught: BLS's own fixture
    already includes `responseTime`, which wasn't modeled before this task."""
    response = BlsResponse(status="REQUEST_SUCCEEDED", responseTime=123)
    assert response.responseTime == 123
