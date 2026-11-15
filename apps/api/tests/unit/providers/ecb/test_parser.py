import json
from datetime import date
from pathlib import Path

from trading_platform.data_sources.providers.ecb.parser import parse_sdmx_json

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "ecb"


def test_parse_sdmx_json_resolves_currency_per_series_key() -> None:
    payload = json.loads((FIXTURES / "multi_currency_sdmx.json").read_text(encoding="utf-8"))
    rows = parse_sdmx_json(payload)

    assert len(rows) == 4
    usd_rows = [r for r in rows if r.currency == "USD"]
    gbp_rows = [r for r in rows if r.currency == "GBP"]
    assert len(usd_rows) == 2
    assert len(gbp_rows) == 2
    assert {r.observation_date for r in usd_rows} == {date(2026, 9, 9), date(2026, 9, 10)}

    first_usd = next(r for r in usd_rows if r.observation_date == date(2026, 9, 9))
    assert first_usd.value == 1.0864
