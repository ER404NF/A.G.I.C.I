"""Alpaca's health module now just re-exports the shared mechanism.

The mechanism itself is tested generically in
`tests/unit/data_sources/test_health.py`.
"""

from trading_platform.data_sources.providers.alpaca.health import ProviderHealth, check_health


def test_alpaca_health_module_reexports_the_shared_mechanism() -> None:
    assert check_health is not None
    assert ProviderHealth is not None
