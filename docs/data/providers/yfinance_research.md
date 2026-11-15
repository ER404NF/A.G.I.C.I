# yfinance (unofficial research fallback)

**Purpose:** Personal-research-only historical price fallback (e.g. BIST
tickers with `.IS` suffix).
**Cost:** Free.
**Rights/usage limitations:** Unofficial, unaffiliated with Yahoo;
research/educational/personal use only; never the sole source for a
live automated execution decision.
**Account creation:** None.
**Authentication:** None.
**Base URLs:** None of ours: the `yfinance` package (optional extra `research-fallback`, version 1.7.0 locked) talks to Yahoo Finance's own endpoints with its own session. Install: `uv sync --extra research-fallback`.
**Example request:** `YfinanceResearchProvider(enabled=True).get_daily_bars('TR:BIST:THYAO', 'THYAO.IS', start=date(2026, 10, 1), end=date(2026, 11, 3))` -> `Ticker('THYAO.IS').history(start=..., end=..., interval='1d', auto_adjust=False, actions=True)`.
**Example response location:** Synthetic frames in `apps/api/tests/unit/providers/yfinance_research/`.
**Rate limits:** None published by Yahoo for this unofficial use; one request per call is made. Not looped.
**Coverage:** Daily bars (`1d`) of any Yahoo symbol, with dividends and splits; BIST symbols carry the `.IS` suffix.
**Known gaps:** Daily only. Off unless `enabled=True`. Yahoo's prices are float32 values (e.g. 242.1999969482422) and are kept exactly as received. A missing price drops the row and is counted, never filled. Not used by any default path; the market-data policy keeps `yahoo_yfinance` disabled and refuses it in a PUBLIC deployment.
**Canonical mapping:** `providers/yfinance_research/mapper.py` →
`OHLCVBar`, `source="yfinance_research"`,
`trust_class=TIER_D_UNOFFICIAL_RESEARCH`. `adjustment` reflects the
caller's `auto_adjust` flag (`PROVIDER_ADJUSTED_UNKNOWN` if true, `RAW`
if false) — never claims a stronger guarantee than yfinance itself does.
**Retry policy:** None: one attempt. yfinance owns its HTTP session; a failure is reported by exception type only.
**Cache policy:** None.
**Point-in-time concerns:** N/A.
**Health check:** `YfinanceResearchProvider.health()` -> a 5-day history of THYAO.IS; UP when it returns the columns and at least one row. Live on 2026-11-03: UP (about 7 s).
**Tests:** `apps/api/tests/unit/providers/yfinance_research/` (mapper; shim with a fake downloader, skipped where pandas is absent).
**Official documentation URLs:** `github.com/ranaroussi/yfinance`
**Last verified date:** 2026-11-03: one live history of THYAO.IS (14 bars) and one health probe, read-only.