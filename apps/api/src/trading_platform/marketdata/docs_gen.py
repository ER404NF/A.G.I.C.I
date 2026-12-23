"""Generated market-data source guide (M4.147, M4.148): ``docs/generated/market-data-sources.md``.

Rendered from the source policy, the recorded limits and the adapter registry, so the guide cannot
drift from what the code enforces (a contract test compares the file with this output).

The "Adapter" column never depends on the machine that renders it: which adapters exist is read from
the registry's static table, not from whether anyone's keys happen to be configured.
"""

from __future__ import annotations

from trading_platform.marketdata.providers.limits import SOURCE_LIMITS
from trading_platform.marketdata.providers.policy import DEFAULT_RULES
from trading_platform.marketdata.providers.registry import BUILTIN_FACTORIES

HEADER = (
    "Provider",
    "Quality",
    "Default",
    "Purposes",
    "Deployment",
    "Adapter",
    "Limits",
    "Limits source",
    "Data rights",
)

#: what each built-in adapter does and how far it has been proven; a built-in without a note here
#: fails the contract test, so the guide cannot say "none" about an adapter that exists
ADAPTER_NOTES: dict[str, str] = {
    "alpaca": (
        "built in: REST bars (`AlpacaMarketDataProvider`) and WebSocket stream "
        "(`AlpacaWsTransport`); needs the owner's keys; never run against the live service"
    ),
    "coinbase_exchange": (
        "built in: REST candles (`CoinbaseExchangeProvider`) and public WebSocket "
        "(`CoinbaseWsTransport`); no keys; run against the live service"
    ),
}

NO_ADAPTER = "none in this build"

INTRO = """
# Market-data sources (generated)

Generated from `marketdata/providers/policy.py`, `providers/limits.py` and the adapter registry. Do
not edit by hand:

cd apps/api && uv run python ../../scripts/generate_market_data_sources.py

* **Alpaca's adapter is built but has never been run against the live service**: that needs the
  owner's keys. Its limits were read from Alpaca's documentation on 2026-11-05 (see "Limits
  source"); nothing about them has been confirmed by calling Alpaca. Coinbase Exchange's REST
  candles and public WebSocket were run against the live service (2026-10-09, 2026-11-03); its
  request rate is the one Coinbase documents (10 requests per second per IP).
* **Tiingo (forex) is for the chart only and held in memory only** (`TiingoFxTransport`,
  `TiingoFxHistory`), so the adapter column, which lists adapters that store candles, says none. It
  has never been run against the live service (needs a token).
* **yfinance's limits are assumptions** taken from the project specification and were never
  verified against the provider.
* **Execution is denied for every provider.** Paper and live execution purposes are not allowed in
  M4 for any source, whatever its quality.
* **Reference data is not a price.** ECB and U.S. Treasury observations are dated reference values,
  never quotes or bar data.
* **Unofficial is never official.** yfinance is labeled `UNOFFICIAL_PERSONAL` and is never presented
  as official Borsa Istanbul data.

"""

_PIPE = "|"
_ESCAPED_PIPE = "\\" + "|"


def _limits_text(provider_id: str) -> str:
    limits = SOURCE_LIMITS.get(provider_id)
    if limits is None:
        return "none recorded"
    parts = [limits.coverage]
    if limits.max_live_symbols is not None:
        parts.append(f"{limits.max_live_symbols} live symbols")
    if limits.history_start:
        parts.append(f"history from {limits.history_start}")
    if limits.historical_requests_per_minute is not None:
        parts.append(f"{limits.historical_requests_per_minute} historical requests/min")
    if limits.recent_history_restriction_minutes is not None:
        parts.append(f"newest {limits.recent_history_restriction_minutes} min withheld")
    if limits.intraday_history_days is not None:
        parts.append(f"intraday history {limits.intraday_history_days} days")
    if limits.max_candles_per_request is not None:
        parts.append(f"{limits.max_candles_per_request} candles/request")
    parts.append("consolidated" if limits.consolidated else "not consolidated")
    return "; ".join(parts)


def _adapter_text(provider_id: str) -> str:
    if provider_id in BUILTIN_FACTORIES:
        return ADAPTER_NOTES[provider_id]
    return NO_ADAPTER


def _cell(text: str) -> str:
    return text.replace(_PIPE, _ESCAPED_PIPE).replace("\n", " ")


def render_market_sources_doc() -> str:
    rows = []
    for rule in DEFAULT_RULES.values():
        limits = SOURCE_LIMITS.get(rule.provider_id)
        rows.append(
            (
                f"`{rule.provider_id}`",
                rule.quality.value,
                "enabled" if rule.enabled else "disabled",
                ", ".join(sorted(p.value for p in rule.allowed_purposes)),
                ", ".join(sorted(m.value for m in rule.allowed_deployment_modes)),
                _adapter_text(rule.provider_id),
                _limits_text(rule.provider_id),
                limits.provenance if limits else "none recorded",
                limits.data_rights if limits else "not recorded: terms not reviewed",
            )
        )
    lines = [
        "| " + " | ".join(HEADER) + " |",
        "| " + " | ".join("---" for _ in HEADER) + " |",
        *("| " + " | ".join(_cell(c) for c in row) + " |" for row in rows),
    ]
    return INTRO + "\n".join(lines) + "\n"
