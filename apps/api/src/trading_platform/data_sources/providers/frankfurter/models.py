"""Raw Frankfurter v2 API response model.

Confirmed live 2026-09-13: both `/v2/rates?base=...` (array of these) and
`/v2/rate/{base}/{quote}` (a single one) use this flat shape.
"""

from __future__ import annotations

from datetime import date

from trading_platform.data_sources.raw_model import RawProviderModel


class FrankfurterRate(RawProviderModel):
    date: date
    base: str
    quote: str
    rate: float
