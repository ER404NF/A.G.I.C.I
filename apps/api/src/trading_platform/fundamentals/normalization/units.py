"""Unit families (M8.19). The unit is part of a fact's identity; a metric declares which family it
expects and a mismatch is a status, never a silent conversion."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

_CURRENCY = re.compile(r"^[A-Z]{3}$")
_PER_SHARE = re.compile(r"^([A-Z]{3})/shares$")


class UnitFamily(StrEnum):
    CURRENCY = "CURRENCY"  # USD, EUR, TRY
    PER_SHARE = "PER_SHARE"  # USD/shares
    SHARES = "SHARES"
    PURE = "PURE"
    OTHER = "OTHER"


@dataclass(frozen=True)
class UnitInfo:
    family: UnitFamily
    currency: str | None


def classify_unit(unit: str) -> UnitInfo:
    if _CURRENCY.match(unit):
        return UnitInfo(UnitFamily.CURRENCY, unit)
    per_share = _PER_SHARE.match(unit)
    if per_share:
        return UnitInfo(UnitFamily.PER_SHARE, per_share.group(1))
    if unit == "shares":
        return UnitInfo(UnitFamily.SHARES, None)
    if unit == "pure":
        return UnitInfo(UnitFamily.PURE, None)
    return UnitInfo(UnitFamily.OTHER, None)
