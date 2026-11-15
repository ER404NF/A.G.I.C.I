"""Loads the REAL config/data_sources.yaml, not a fixture copy — this test
fails if the registry schema and the committed YAML ever drift apart."""

from pathlib import Path

from trading_platform.data_sources.config_loader import load_registry_from_yaml

REPO_CONFIG_PATH = Path(__file__).resolve().parents[5] / "config" / "data_sources.yaml"


def test_repo_config_path_resolves_correctly() -> None:
    assert REPO_CONFIG_PATH.is_file(), f"expected {REPO_CONFIG_PATH} to exist"


def test_real_registry_yaml_loads_and_validates() -> None:
    registry = load_registry_from_yaml(REPO_CONFIG_PATH)
    assert (
        len(registry) >= 18
    )  # every provider adapter built through M0.29 plus the 2 deferred ones


def test_real_registry_includes_every_built_provider() -> None:
    registry = load_registry_from_yaml(REPO_CONFIG_PATH)
    for provider_id in (
        "alpaca_iex",
        "sec_edgar",
        "sec_edgar_filing_discovery",
        "fred",
        "bls",
        "us_treasury",
        "ecb",
        "frankfurter",
        "coinbase",
        "gdelt",
        "federal_reserve",
        "manual_csv",
    ):
        assert registry.get(provider_id) is not None


def test_mkk_kap_prod_is_correctly_blocked() -> None:
    registry = load_registry_from_yaml(REPO_CONFIG_PATH)
    entry = registry.get("mkk_kap_prod")
    assert entry.enabled is False
    assert entry.zero_budget_compatible is False
    assert entry.cost_tier == "contract_required"
