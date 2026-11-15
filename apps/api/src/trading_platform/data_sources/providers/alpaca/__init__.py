"""Alpaca Basic / IEX market-data adapter.

Source: spec/milestones/M00.md M0.7 (US equities and ETFs).

M0.7.1 Why selected: Alpaca's Trading API Basic market-data plan is
currently $0. It provides US stocks/ETFs, real-time IEX coverage, 30
simultaneous WebSocket symbol subscriptions, historical coverage since
2016, 200 historical REST calls/minute, and free paper trading. The free
feed is IEX only, not the consolidated US market: every canonical record
this adapter produces is labelled ``feed="iex"`` and must never be
described as full consolidated US volume (M0.7.1).

Reverified 2026-09-13 against https://docs.alpaca.markets/docs/about-market-data-api
and https://docs.alpaca.markets/docs/real-time-stock-pricing-data
(REV-ALPACA-DATA): REST base URL, IEX-only Basic scope, 200 req/min limit,
and the ``wss://stream.data.alpaca.markets/v2/iex`` stream URL all still
match this milestone's research-time assumptions.
"""
