# ADR-0102: Live forex from Tiingo

Date: 2026-12-13. Status: accepted (owner: "Yes, build it").

## Context

The owner wants currency pairs shown and charted like any instrument, for day trading on the demo
account. The platform only had the ECB's daily reference rates.

## Decision

- Live top-of-book from Tiingo's forex websocket (`wss://api.tiingo.com/fx`), with the owner's own
  free token. Message shapes are recorded in `providers/tiingo_fx.py`.
- Ten major pairs are added as `FX_SPOT_PAIR` instruments with stable ids, when the token is set.
- Forex has no public trades, so 1-minute candles are built from the MID price. Volume is 0;
  trade count and VWAP are absent. A late quote never rewrites a finished candle.
- The provider is off until a token is set, and allowed only in a LOCAL_PERSONAL deployment
  (Tiingo's free plan is for the account holder's own use).
- Demo fills still require a USD-quoted instrument (ADR-0101): EUR/USD, GBP/USD, AUD/USD and
  NZD/USD trade; USD/JPY and other non-USD-quoted pairs are chart only.

## Not done, and not to be claimed

- The live service has not been called: no token exists yet.
- No history is loaded, so a chart starts empty and fills from the moment it is watched.
  Candles exist only for pairs someone was watching.
- No forex trading calendar: weekends and holidays simply have no candles.
