from datetime import UTC, datetime

from trading_platform.data_sources.contracts import AdjustmentMode, OHLCVBar
from trading_platform.data_sources.provenance import DataResponse, wrap_with_provenance
from trading_platform.data_sources.registry import ProviderRegistryEntry

UTC = UTC


def _alpaca_entry() -> ProviderRegistryEntry:
    return ProviderRegistryEntry(
        id="alpaca_iex",
        name="Alpaca Market Data - IEX",
        asset_classes=["us_equity"],
        data_types=["bar"],
        cost_tier="free",
        trust_class="TIER_B_LICENSED_VENDOR",
        auth_type="header_key_secret",
        production_allowed_for_this_project=True,
        external_redistribution_allowed=False,
    )


def _bar() -> OHLCVBar:
    return OHLCVBar(
        instrument_id="US:NASDAQ:AAPL",
        timeframe="1Min",
        bar_start=datetime(2026, 9, 10, 13, 30, tzinfo=UTC),
        bar_end=datetime(2026, 9, 10, 13, 31, tzinfo=UTC),
        open=100.0,
        high=101.0,
        low=99.0,
        close=100.5,
        volume=1000.0,
        adjustment=AdjustmentMode.RAW,
        source="alpaca_iex",
        received_at=datetime(2026, 9, 10, 13, 31, 1, tzinfo=UTC),
    )


def test_wrap_with_provenance_matches_the_m030_envelope_shape() -> None:
    retrieved_at = datetime(2026, 9, 10, 13, 31, 2, tzinfo=UTC)
    response = wrap_with_provenance(
        [_bar()], provider_entry=_alpaca_entry(), retrieved_at=retrieved_at, coverage="IEX_ONLY"
    )

    assert isinstance(response, DataResponse)
    assert len(response.data) == 1
    assert response.provenance.provider == "alpaca_iex"
    assert response.provenance.trust_class == "TIER_B_LICENSED_VENDOR"
    assert response.provenance.coverage == "IEX_ONLY"
    assert response.provenance.retrieved_at == retrieved_at


def test_data_response_serializes_to_the_exact_m030_json_shape() -> None:
    response = wrap_with_provenance(
        [_bar()],
        provider_entry=_alpaca_entry(),
        retrieved_at=datetime(2026, 9, 10, 13, 31, 2, tzinfo=UTC),
        coverage="IEX_ONLY",
    )
    payload = response.model_dump(mode="json")
    assert set(payload.keys()) == {"data", "provenance"}
    assert set(payload["provenance"].keys()) == {
        "provider",
        "trust_class",
        "coverage",
        "retrieved_at",
    }
