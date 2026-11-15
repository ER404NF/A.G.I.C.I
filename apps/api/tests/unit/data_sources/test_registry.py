import pytest

from trading_platform.data_sources.metrics import DataMetrics
from trading_platform.data_sources.registry import (
    DataRequest,
    NoUsableProviderError,
    ProviderRegistry,
    ProviderRegistryEntry,
    UnknownProviderError,
    select_provider,
)


def _entry(**overrides: object) -> ProviderRegistryEntry:
    base = dict(
        id="test_provider",
        name="Test Provider",
        asset_classes=["us_equity"],
        data_types=["bar"],
        cost_tier="free",
        trust_class="TIER_B_LICENSED_VENDOR",
        auth_type="none",
        production_allowed_for_this_project=True,
        external_redistribution_allowed=False,
    )
    base.update(overrides)
    return ProviderRegistryEntry(**base)


def test_registry_rejects_unknown_provider_id() -> None:
    registry = ProviderRegistry.from_entries([_entry()])
    with pytest.raises(UnknownProviderError):
        registry.get("does_not_exist")


def test_registry_get_returns_known_provider() -> None:
    registry = ProviderRegistry.from_entries([_entry()])
    assert registry.get("test_provider").name == "Test Provider"


def test_registry_find_filters_by_asset_class_and_data_type() -> None:
    registry = ProviderRegistry.from_entries(
        [
            _entry(id="a", asset_classes=["us_equity"], data_types=["bar"]),
            _entry(id="b", asset_classes=["fx"], data_types=["bar"]),
        ]
    )
    matches = registry.find(asset_class="us_equity", data_type="bar")
    assert [m.id for m in matches] == ["a"]


def test_select_provider_prefers_lower_trust_rank() -> None:
    registry = ProviderRegistry.from_entries(
        [
            _entry(id="aggregator", trust_class="TIER_C_OPEN_AGGREGATOR"),
            _entry(id="official", trust_class="TIER_A_PRIMARY_OFFICIAL"),
        ]
    )
    trust_rank = {"TIER_A_PRIMARY_OFFICIAL": 0, "TIER_C_OPEN_AGGREGATOR": 2}
    chosen = select_provider(
        registry, DataRequest(asset_class="us_equity", data_type="bar"), trust_rank=trust_rank
    )
    assert chosen.id == "official"


def test_select_provider_excludes_disabled_providers() -> None:
    registry = ProviderRegistry.from_entries([_entry(id="disabled", enabled=False)])
    with pytest.raises(NoUsableProviderError):
        select_provider(
            registry, DataRequest(asset_class="us_equity", data_type="bar"), trust_rank={}
        )


def test_select_provider_excludes_down_providers() -> None:
    registry = ProviderRegistry.from_entries([_entry(id="p")])
    with pytest.raises(NoUsableProviderError):
        select_provider(
            registry,
            DataRequest(asset_class="us_equity", data_type="bar"),
            trust_rank={},
            health_status={"p": "DOWN"},
        )


def test_select_provider_excludes_non_free_providers() -> None:
    registry = ProviderRegistry.from_entries([_entry(id="paid", cost_tier="contract_required")])
    with pytest.raises(NoUsableProviderError):
        select_provider(
            registry, DataRequest(asset_class="us_equity", data_type="bar"), trust_rank={}
        )


def test_list_enabled_excludes_disabled_providers() -> None:
    registry = ProviderRegistry.from_entries(
        [
            _entry(id="a", enabled=True),
            _entry(id="b", enabled=False),
        ]
    )
    assert [e.id for e in registry.list_enabled()] == ["a"]


def test_by_asset_class_matches_regardless_of_data_type() -> None:
    registry = ProviderRegistry.from_entries(
        [
            _entry(id="a", asset_classes=["us_equity"], data_types=["bar"]),
            _entry(id="b", asset_classes=["us_equity"], data_types=["fundamentals"]),
            _entry(id="c", asset_classes=["fx"], data_types=["bar"]),
        ]
    )
    matches = registry.by_asset_class("us_equity")
    assert {e.id for e in matches} == {"a", "b"}


def test_by_asset_class_returns_empty_for_unknown_asset_class() -> None:
    registry = ProviderRegistry.from_entries([_entry()])
    assert registry.by_asset_class("crypto") == []


_RANK = {"TIER_A_PRIMARY_OFFICIAL": 0, "TIER_C_OPEN_AGGREGATOR": 2}
_REQUEST = DataRequest(asset_class="us_equity", data_type="bar")


def _two() -> ProviderRegistry:
    return ProviderRegistry.from_entries(
        [
            _entry(id="aggregator", trust_class="TIER_C_OPEN_AGGREGATOR"),
            _entry(id="official", trust_class="TIER_A_PRIMARY_OFFICIAL"),
        ]
    )


def test_skipping_a_down_provider_for_another_is_counted_as_a_fallback() -> None:
    metrics = DataMetrics()
    chosen = select_provider(
        _two(),
        _REQUEST,
        trust_rank=_RANK,
        health_status={"official": "DOWN"},
        metrics=metrics,
    )
    assert chosen.id == "aggregator"
    assert (
        metrics.get("data_provider_fallback_total", **{"from": "official", "to": "aggregator"}) == 1
    )


def test_choosing_the_preferred_provider_is_not_a_fallback() -> None:
    metrics = DataMetrics()
    chosen = select_provider(_two(), _REQUEST, trust_rank=_RANK, metrics=metrics)
    assert chosen.id == "official" and metrics.snapshot() == {}


def test_a_down_provider_that_was_not_the_preferred_one_is_not_a_fallback() -> None:
    metrics = DataMetrics()
    chosen = select_provider(
        _two(), _REQUEST, trust_rank=_RANK, health_status={"aggregator": "DOWN"}, metrics=metrics
    )
    assert chosen.id == "official" and metrics.snapshot() == {}
