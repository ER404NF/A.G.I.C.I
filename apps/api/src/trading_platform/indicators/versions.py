"""Frozen M06 indicator engine and compatibility identifiers.

These values are part of the reproducibility contract.  Changing an algorithm's
numbers requires its registry version to change; changing shared engine semantics
requires ``ENGINE_VERSION`` to change.  A compatibility profile is never an
instruction to silently approximate another implementation.
"""

from __future__ import annotations

from enum import StrEnum

ENGINE_VERSION = "1"
NUMERIC_TYPE = "float64"


class CompatibilityProfile(StrEnum):
    """Versioned numerical conventions accepted by indicator specifications."""

    PLATFORM_V1 = "PLATFORM_V1"
    TALIB_0_7_1 = "TALIB_0_7_1"
    # Named by M6.3, but deliberately unsupported until equal-input reference
    # validation exists.  The registry refuses it instead of relabelling PLATFORM_V1.
    TRADINGVIEW_V6_REFERENCE = "TRADINGVIEW_V6_REFERENCE"
