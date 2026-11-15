"""Coinbase public market data adapter — crypto.

Source: spec/milestones/M00.md M0.18.

M0.18.1 Why selected: Coinbase Exchange documents a public WebSocket
market-data feed available without authentication.

Reverified 2026-09-13:
- WebSocket URLs against
  https://docs.cdp.coinbase.com/exchange/websocket-feed/overview:
  production `wss://ws-feed.exchange.coinbase.com` and sandbox
  `wss://ws-feed-public.sandbox.exchange.coinbase.com` both match M0.18.2/
  M0.18.3 exactly. Subscribe message shape confirmed (M0.18.4).
- REST against
  https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/public/get-public-product-candles:
  base `https://api.coinbase.com/api/v3/brokerage`, path
  `/market/products/{product_id}/candles`, confirmed live as public
  (no authentication). The other listed public endpoints
  (`/market/products`, `/market/products/{product_id}`,
  `/market/products/{product_id}/ticker`, `/market/product_book`) were
  **not** individually fetched-and-confirmed this pass — only inferred
  from the same `/market/` prefix pattern plus the spec's own listing
  (M0.18.5). Flagged rather than presented as independently verified.

M0.18.4 (Coinbase's own documentation) explicitly warns that WebSocket
sequence gaps can occur; this adapter must detect them and reconstruct
state rather than silently continuing with a corrupted book — see
`websocket.py`'s `SequenceGapDetector`.
"""
