from datetime import date
from pathlib import Path

from trading_platform.data_sources.providers.treasury.parser import parse_treasury_csv

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "treasury"


def test_parse_treasury_csv_maps_standard_maturity_columns() -> None:
    csv_text = (FIXTURES / "yield_curve_2026.csv").read_text(encoding="utf-8")
    rows = parse_treasury_csv(csv_text)

    assert len(rows) == 2
    first = rows[0]
    assert first.row_date == date(2026, 9, 9)
    assert first.yields_by_tenor["10Y"] == 4.12
    assert first.yields_by_tenor["1M"] == 4.20
    # bank-discount/coupon-equivalent short-bill columns are not mapped
    assert "4 Wk Bank Discount" not in first.yields_by_tenor
    assert len(first.yields_by_tenor) == len(
        {"1M", "1.5M", "2M", "3M", "4M", "6M", "1Y", "2Y", "3Y", "5Y", "7Y", "10Y", "20Y", "30Y"}
    )
