import json
from pathlib import Path

import pytest

from trading_platform.data_sources.providers.sec.ticker_map import TickerMap, format_cik

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "sec"


@pytest.mark.parametrize(
    "raw,expected", [(320193, "0000320193"), ("320193", "0000320193"), (1, "0000000001")]
)
def test_format_cik_pads_to_ten_digits(raw: int | str, expected: str) -> None:
    assert format_cik(raw) == expected


def test_format_cik_rejects_non_numeric() -> None:
    with pytest.raises(ValueError):
        format_cik("AAPL")


def test_format_cik_rejects_too_many_digits() -> None:
    with pytest.raises(ValueError):
        format_cik("12345678901")


def test_ticker_map_resolves_known_ticker_to_padded_cik() -> None:
    payload = json.loads((FIXTURES / "company_tickers.json").read_text(encoding="utf-8"))
    ticker_map = TickerMap.from_payload(payload)
    assert ticker_map.cik_for_ticker("AAPL") == "0000320193"
    assert ticker_map.cik_for_ticker("aapl") == "0000320193"  # case-insensitive
    assert ticker_map.name_for_ticker("AAPL") == "Apple Inc."
    assert len(ticker_map) == 2


def test_ticker_map_rejects_unknown_ticker() -> None:
    payload = json.loads((FIXTURES / "company_tickers.json").read_text(encoding="utf-8"))
    ticker_map = TickerMap.from_payload(payload)
    with pytest.raises(KeyError):
        ticker_map.cik_for_ticker("NOPE")
