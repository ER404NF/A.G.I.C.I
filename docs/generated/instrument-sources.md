# Instrument-master sources

<!-- GENERATED from config/instrument_master.yaml by scripts/generate_instrument_sources.py. Do not edit by hand. -->

Automated sources are fetched by `trading-platform instrument-master refresh`; manual sources are imported from a file a person saved. "Last verified" is when a person last checked the URL/format against the official documentation; `not verified` means nobody has, and none of these URLs was fetched while building the code.

| Source | Asset scope | Official URL | Auth | Cost | Refresh cadence | Parser | Rights/access note | Last verified | Last successful snapshot |
|---|---|---|---|---|---|---|---|---|---|
| `iso_mic` | ISO 10383 market identifier codes - venue registry (venues only, no instruments) | https://www.iso20022.org/sites/default/files/ISO10383_MIC/ISO10383_MIC.csv | none | free | monthly | `iso_mic` | ISO 10383 registry published by the ISO 20022 RA; verify reuse terms before redistributing. | 2026-11-03 automated live check: 2889 records, 0 unparsable; the header is in tests/fixtures/data/instrument_master | run `trading-platform instrument-master status` |
| `nasdaq_listed` | U.S. Nasdaq-listed securities (stocks, ETFs, others; mixed types) | https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt | none | free | daily (reconciliation anchor) | `nasdaq_listed_pipe` | Public reference-data file; verify Nasdaq Trader terms before redistributing. | 2026-11-03 automated live check: 5614 rows, 0 unparsable; the header and footer are in tests/fixtures/data/instrument_master | run `trading-platform instrument-master status` |
| `nasdaq_other_listed` | U.S. NYSE / NYSE American / NYSE Arca / Cboe / IEX-listed securities | https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt | none | free | daily (reconciliation anchor) | `nasdaq_otherlisted_pipe` | Public reference-data file; verify Nasdaq Trader terms before redistributing. | 2026-11-03 automated live check: 7665 rows, 0 unparsable; the header and footer are in tests/fixtures/data/instrument_master | run `trading-platform instrument-master status` |
| `nasdaq_mfunds` | Nasdaq Fund Network mutual / money-market / UIT symbol directory (M3.2.14) | https://www.nasdaqtrader.com/dynamic/SymDir/mfundslist.txt | none | free | daily when enabled | `nasdaq_mfunds_pipe` | Nasdaq Fund Network data - internal non-commercial use only unless separately licensed; public or commercial redistribution needs review. | 2026-11-03: the file is NOT PUBLISHED. https://www.nasdaqtrader.com/dynamic/SymDir/mfundslist.txt answers 302 to the site's 404 page, ftp://ftp.nasdaqtrader.com/symboldirectory/mfundslist.txt answers 550, and the FTP directory listing has no such file, although Nasdaq's SymbolDirDefs page still documents it (Fund Symbol, Fund Name, Fund Family Name, Type, Category, Pricing Agent). A parser would have to guess the header, so none is written. | run `trading-platform instrument-master status` |
| `sec_company_tickers_exchange` | U.S. SEC registrants - issuer/CIK enrichment (staged only; not yet reconciled) | https://www.sec.gov/files/company_tickers_exchange.json | declared User-Agent (SEC_USER_AGENT_APP_NAME + SEC_USER_AGENT_CONTACT_EMAIL) | free | daily | `sec_company_tickers_exchange` | SEC fair-access policy applies (declared identity, <= 10 requests/second). | not verified | run `trading-platform instrument-master status` |
| `coinbase_public_products` | Coinbase spot crypto products (pair identity + provider status; no prices) | https://api.coinbase.com/api/v3/brokerage/market/products | none (public market endpoint) | free | daily | `coinbase_public_products` | Public market endpoint; check Coinbase developer terms before redistributing. | 2026-11-03 automated live check: 927 products, 0 unparsable; a 6-product excerpt is in tests/fixtures/data/instrument_master | run `trading-platform instrument-master status` |
| `ecb_fx_reference_series` | ECB euro foreign-exchange reference pairs (information only, not executable) | https://data-api.ecb.europa.eu/service/data/EXR/D..EUR.SP00.A?detail=serieskeysonly&format=csvdata | none | free | weekly | `ecb_fx_reference_series` | ECB reference rates are for information purposes; see ECB reuse terms. | 2026-11-03 automated live check: 44 series, 0 unparsable; the whole file is in tests/fixtures/data/instrument_master | run `trading-platform instrument-master status` |
| `treasury_auctions` | U.S. Treasury bills / notes / bonds / TIPS / FRNs (CUSIP identity; most recent 10000 auction rows) | https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/auctions_query?fields=cusip,security_type,security_term,auction_date,issue_date,maturity_date,reopening,inflation_index_security,floating_rate&sort=-auction_date&page[size]=10000 | none | free | daily | `treasury_auctions` | U.S. government data (Fiscal Data); no known restriction, cite the source. | 2026-11-03 automated live check: 4478 auction rows, 0 unparsable; a 15-row excerpt is in tests/fixtures/data/instrument_master | run `trading-platform instrument-master status` |
| `kap_bist_companies` (manual) | Borsa Istanbul companies - current company codes (company directory, NOT every tradable security class) | https://www.kap.org.tr/en/bist-sirketler | none (public page) | free to view | weekly during the prototype (manual) | `kap_bist_companies` | Unattended HTML fetching is NOT enabled - automation/redistribution rights are unverified; the M0 KAP production-API authorization constraints remain binding. | not verified | run `trading-platform instrument-master status` |

## Anomaly gates (project defaults, not external standards)

- record count drop versus the last accepted snapshot: more than 20% aborts reconciliation
- unparsable rows: more than 5% aborts reconciliation
- an HTML/binary body, a missing header, all-corrupt symbols or an empty file also abort

## Nasdaq `otherlisted` exchange code to MIC (project mapping; verify before extending)

- `A` -> `XASE`
- `N` -> `XNYS`
- `P` -> `ARCX`
- `V` -> `IEXG`
- `Z` -> `BATS`

## Manual import commands

### `kap_bist_companies`
- `trading-platform instrument-master import-kap --file <saved-page.html>`
- `trading-platform instrument-master import-kap-csv --file <companies.csv>`
