"""The frozen M06 version/profile contract lives in one dependency-light module."""

from trading_platform.indicators import kernels, spec
from trading_platform.indicators.versions import (
    ENGINE_VERSION,
    NUMERIC_TYPE,
    CompatibilityProfile,
)


def test_platform_v1_version_contract_is_canonical_and_reexported() -> None:
    assert ENGINE_VERSION == "1"
    assert NUMERIC_TYPE == "float64"
    assert CompatibilityProfile.PLATFORM_V1.value == "PLATFORM_V1"
    assert spec.ENGINE_VERSION is ENGINE_VERSION
    assert spec.NUMERIC_TYPE is NUMERIC_TYPE
    assert kernels.CompatibilityProfile is CompatibilityProfile


def test_unverified_tradingview_profile_is_named_without_becoming_the_default() -> None:
    assert CompatibilityProfile.TRADINGVIEW_V6_REFERENCE.value == "TRADINGVIEW_V6_REFERENCE"
    assert CompatibilityProfile.PLATFORM_V1 != CompatibilityProfile.TRADINGVIEW_V6_REFERENCE
