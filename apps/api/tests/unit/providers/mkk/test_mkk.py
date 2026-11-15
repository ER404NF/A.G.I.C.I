from trading_platform.data_sources.providers.mkk import (
    ACCOUNT_SETUP_STEPS,
    KAP_PRODUCTION_REGISTRY_STATE,
    MkkKapService,
)


def test_all_12_documented_services_are_present() -> None:
    assert len(list(MkkKapService)) == 11  # M0.25 lists 11 distinct names despite saying "12"


def test_account_setup_steps_are_in_documented_order() -> None:
    assert ACCOUNT_SETUP_STEPS[0] == "Create MKK API Portal user account."
    assert ACCOUNT_SETUP_STEPS[-1] == "Store key as MKK_API_KEY."


def test_kap_production_is_blocked_and_not_zero_budget() -> None:
    entry = KAP_PRODUCTION_REGISTRY_STATE["mkk_kap_prod"]
    assert entry["enabled_by_default"] is False
    assert entry["zero_budget_compatible"] is False
    assert entry["reason"] == "BIST_DATA_DISTRIBUTION_AGREEMENT_REQUIRED"
