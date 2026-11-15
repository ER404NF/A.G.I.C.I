# M0 summary — priority, limitations, references, final decision

Source: `spec/milestones/M00.md` M0.49, M0.50, M0.52, M0.53 (no task
packets for any of these — see `docs/PROGRESS.md`'s gap map). Consolidated
into one file since all four are reference/summary material with no
independent code to write, unlike the earlier sections in this series.

## M0.49 Recommended source priority by task

| Task | Priority order | Registry ids |
|------|----------------|--------------|
| US stock chart | Alpaca IEX → Twelve Data (if quota permits) → yfinance (offline personal research only) | `alpaca_iex` → `twelve_data` → `yfinance_research` |
| US fundamentals | SEC EDGAR/Company Facts → SEC raw filing → others for enrichment only | `sec_edgar` |
| US funds | SEC EDGAR/N-PORT/mutual fund datasets → Alpaca for listed ETF prices | `sec_edgar` → `alpaca_iex` |
| Macro | Original official agency for exact release semantics → FRED/ALFRED for normalized research | `fred` (BEA/EIA when the strategy specifically needs them — currently unimplemented, registry `enabled: false`) |
| Daily FX | ECB official → Frankfurter convenience → Twelve Data (limited intraday) | `ecb` → `frankfurter` → `twelve_data` |
| Crypto | Coinbase public market feed | `coinbase` |
| News | Primary official source/RSS → GDELT discovery → article metadata/URL → AI retrieval only when rights permit | `federal_reserve` / `sec_edgar_filing_discovery` → `gdelt` |
| Turkey disclosures | KAP public site (zero-budget, low-volume/manual) → MKK API Portal test product → KAP production REST only after contract/authorization | `kap_public` → `mkk_test` → `mkk_kap_prod` (blocked) |
| Turkey price history | Official Borsa/Broker file if freely available → user-provided/manual CSV → yfinance (personal research only) → future paid/licensed provider | `borsa_istanbul_public` (disabled) → `manual_csv` → `yfinance_research` |

## M0.50 What is intentionally NOT solved in M0

M0 does not claim the zero-budget stack is equivalent to institutional
data. Known, explicit (not hidden) limitations:

1. Alpaca Basic gives IEX-only real-time equities, not full SIP coverage
   — enforced in code: `providers/alpaca/mapper.py` rejects any feed
   other than `"iex"`.
2. Free historical market depth/order-book history is not generally
   available for US equities — not implemented; no adapter claims it.
3. Official complete BIST historical market data is a DataStore product,
   not a guaranteed free API — `borsa_istanbul_public` registry entry:
   `enabled: false`, `HISTORICAL_DATASTORE_DATA`.
4. Official automated BIST non-display usage has licensing implications
   — no BIST scraper exists anywhere in this codebase.
5. KAP production REST requires formal Borsa İstanbul/MKK procedure —
   `mkk_kap_prod` registry entry: `cost_tier: contract_required`.
6. Full FINRA TRACE real-time/historical transaction datasets are
   paid/subscription products — no TRACE adapter implemented
   (`providers/treasury/__init__.py` documents this explicitly).
7. Free general-news systems don't grant redistribution rights to
   copyrighted full article text — GDELT items store metadata/URLs only,
   never full text (`providers/gdelt/mapper.py`).
8. Free intraday FX coverage is quota/terms constrained; ECB is
   reference-rate data, not execution-grade FX quotes —
   `providers/ecb/__init__.py` states this explicitly.
9. Free options data is limited; not a promotion-grade options dataset —
   no options adapter exists.
10. Corporate-action correctness must be validated separately in the
    later market-data/backtesting milestone — `AdjustmentMode` exists
    (M0.34) but cross-provider corporate-action reconciliation is
    explicitly out of M0's scope.

## M0.52 Reference list — verified sources

Every URL below was fetched live and reverified during this session
(2026-09-13) unless marked otherwise; see the per-provider `__init__.py`
docstrings and `docs/evidence/M00.md` for the exact reverification notes.

- **Alpaca**: `docs.alpaca.markets/us/docs/about-market-data-api`,
  `.../us/docs/real-time-stock-pricing-data`, `.../us/reference/stockbars`,
  `.../us/reference/stockbarsingle-1`
- **SEC**: `sec.gov/os/webmaster-faq`,
  `sec.gov/search-filings/edgar-application-programming-interfaces`,
  `sec.gov/files/company_tickers.json`, `sec.gov/files/company_tickers_mf.json`
- **FRED/ALFRED**: `fred.stlouisfed.org/docs/api/fred/series_observations.html`
- **BLS**: `bls.gov/developers/api_signature_v2.htm`
- **BEA**: `apps.bea.gov/api/signup/` (not independently reverified — no
  adapter implemented)
- **EIA**: `eia.gov/developer/` (not independently reverified — no
  adapter implemented)
- **US Treasury**: `home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve`
- **ECB/FX**: `data-api.ecb.europa.eu/service` (⚠️ HTTP 503 on
  reverification attempt 2026-09-13 — see `providers/ecb/__init__.py`),
  `frankfurter.dev` (confirmed live, real shape differs from the
  spec's implied one — see evidence)
- **Twelve Data**: `twelvedata.com/pricing` (credit numbers carried
  forward from spec, not independently reconfirmed)
- **Coinbase**: `docs.cdp.coinbase.com/exchange/websocket-feed/overview`,
  `docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/public/get-public-product-candles`
- **GDELT**: `api.gdeltproject.org/api/v2/doc/doc` (confirmed live)
- **Federal Reserve**: `federalreserve.gov/feeds/feeds.htm`,
  `federalreserve.gov/feeds/press_monetary.xml` (confirmed live)
- **Borsa İstanbul**: `borsaistanbul.com/en/data` (confirmed live, 15-min
  delay stated)
- **MKK/KAP**: `apiportal.mkk.com.tr/`, `kap.org.tr/` (confirmed live);
  KAP REST integration document not independently fetched (contract-gated)
- **yfinance**: `github.com/ranaroussi/yfinance` (not independently
  reverified — no live integration, mapper-only per M0.27 scope decision)

## M0.53 Final implementation decision — concrete source map

```text
US equities/ETFs        -> Alpaca IEX                          [alpaca_iex]
US company fundamentals -> SEC EDGAR/XBRL                      [sec_edgar]
US funds                -> SEC datasets + Alpaca ETF prices    [sec_edgar, alpaca_iex]
Macro                    -> FRED/ALFRED (+ BLS direct)         [fred, bls]
Government yields        -> US Treasury                        [us_treasury]
Daily FX                 -> ECB                                 [ecb]
FX convenience            -> Frankfurter                        [frankfurter]
Limited intraday FX       -> Twelve Data Basic (quota-gated)    [twelve_data, disabled]
Crypto                    -> Coinbase public feed               [coinbase]
General news discovery   -> GDELT                                [gdelt]
Fed news                  -> Federal Reserve RSS                [federal_reserve]
SEC filing discovery      -> SEC RSS/latest filings             [sec_edgar_filing_discovery]
Turkey disclosures        -> KAP public + MKK test portal       [kap_public (disabled), mkk_test (disabled)]
Turkey automated prod KAP -> BLOCKED until formal rights        [mkk_kap_prod, disabled]
Turkey current display    -> Borsa public delayed page/reference [borsa_istanbul_public, disabled]
Turkey historical prices  -> manual import first; yfinance fallback [manual_csv, yfinance_research (disabled)]
Corporate bonds           -> aggregate/free context only; full TRACE out of scope [not implemented]
```

**Determination:** M0 is considered complete for the $0 research/
prototype phase, per the go/no-go gate in `docs/evidence/M0-GO-NO-GO.md`
(GO, with three explicitly tracked partial-coverage items, not structural failures;
the foundation closeout of 2026-11-03 closed them: retry, rate-limit, cache and health coverage
are in `data_sources/http.py`, ADR-0066).

The next milestone is M1 — repository, runtime, database, service
boundaries, authentication, configuration, logging, CI/testing, and
local deployment foundation — using this M0 provider registry as a hard
dependency.
