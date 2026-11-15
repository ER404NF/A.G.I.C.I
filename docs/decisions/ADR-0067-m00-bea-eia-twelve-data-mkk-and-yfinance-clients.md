# ADR-0067 --- M00 clients for BEA, EIA, Twelve Data, MKK/KAP and yfinance, built from the providers' own documentation

Status: Accepted (foundation closeout, items 00-08 to 00-13)

Date: 2026-11-03

## Context

M0 left five providers without a client, each for the same stated reason: the milestone text gives no
endpoint or response schema, and inventing one would break the rule against undocumented capabilities.
The closeout prompt asks for a second look: "no endpoint in the spec" is not an answer if the provider's
own documentation has one. Reading the providers' documentation on 2026-11-03 found that every one of
them publishes enough to build a client:

| Provider | Where the contract is published | Found |
|---|---|---|
| BEA | `apps.bea.gov/api/_pdf/bea_web_service_api_user_guide.pdf` (April 20, 2026) | one URI, five methods, error and throttle shapes, NIPA appendix, limits 100 requests / 100 MB / 30 errors a minute |
| EIA | `eia.gov/opendata/documentation.php` (v2.1.11) and its FAQ | route tree, `data[]` / `facets[]` / `start` / `sort` / `offset` / `length`, 5,000-row page, error shape, no published limit |
| Twelve Data | `twelvedata.com/docs/llms/*.md` | `time_series`, `api_usage`, header authentication, error shape, credits per call |
| MKK / KAP | `apigwdev.mkk.com.tr/api/vyk?openapi`, linked from the public portal page | a complete OpenAPI 3.0.3 document: eleven GET operations named exactly like the M0.25 services, HTTP Basic, Free plan 6 calls a minute |
| yfinance | the package (`yfinance` 1.7.0) and its README | `Ticker.history(...)`, flat columns |

The earlier docstring of `providers/mkk/` said "there is nothing here to fetch-and-confirm": wrong.

## Source requirements

`spec/milestones/M00.md` M0.12, M0.13, M0.17, M0.25-M0.27, M0.36, M0.37, M0.39, M0.40, M0.46, M0.47.

## Decision

1. **One shape per provider**: `models.py` (strict, unknown fields refused), `rest.py` (the only code
   that touches the network, through the shared `ProviderHttp` of ADR-0066), `mapper.py` or the models'
   canonical mapping where a canonical contract fits, `client.py` (the facade other code may hold),
   `health()`. Keys travel where the provider documents (a query parameter for BEA and EIA, which also
   means no URL, error or metric may carry them; a header for Twelve Data and MKK), and every error text
   is either a status, a type name or the provider's own error message.
2. **Limits and quotas are the provider's, cited**: BEA 100/min (adapter 80, never `ALL`/`X`, a 429
   waited out, not retried); EIA unpublished (documented burst < 5/s, adapter 2/s); Twelve Data credits
   spent before the call and never retried; MKK Free plan 6/min (adapter 5, a 429 not retried in place).
3. **Nothing is claimed live that was not**: none of BEA, EIA, Twelve Data or MKK was called, because
   each needs the owner's key or an approved account (OWNER-ACTIONS 2c-2f). Fixtures are the providers'
   documented structures with invented values, except `tests/fixtures/data/mkk/vyk_openapi_0.0.1.json`,
   which IS the vendor's published document, saved so contract tests compare the client with it. The MKK
   list endpoints are typed as one item in the document while described as lists; both are accepted
   until a real response settles it.
4. **Canonical mapping only where the contract fits**: BEA and EIA rows become `MacroObservation`
   (period -> first day of the period; `(NA)`, `(D)`, `NA`, empty -> `None`; vintage = retrieval day);
   Twelve Data intraday bars become raw UTC `OHLCVBar` (a daily bar is an exchange-local date, not an
   instant, so it raises; a missing volume is mapped to 0.0 and flagged `volume_available=False`);
   KAP disclosures are not mapped to a canonical contract in M0 (M9 maps them to events).
5. **yfinance** becomes an optional `research-fallback` extra (locked: yfinance 1.7.0, pandas 3.1.0,
   numpy 2.5.4 and their dependencies; no existing package changed version). The provider cannot be built
   unless `enabled=True`; its output is labelled `TIER_D_UNOFFICIAL_RESEARCH` (and
   `PROVIDER_ADJUSTED_UNKNOWN` if auto-adjusted); a changed frame is a named failure; a row with a
   missing price is dropped and counted. It was called once live (THYAO.IS, 14 bars).
6. **Borsa Istanbul gets no client** (00-12): M0.23 says not to build a high-frequency scraper against
   the public pages and to keep the manual-import path (M0.28), the page carries charts and bulletins for
   people ("All data are 15 min delayed", re-read 2026-11-03), and the historical sets are sold. The
   manual CSV provider is the supported route; this is the spec's own exclusion.

## Alternatives considered

* Wait for the keys. Rejected: the contracts are public and the clients can be built and contract-tested
  now; only the first live call is the owner's.
* Use each provider's official SDK (Twelve Data, EIA have them). Rejected: a second HTTP stack outside
  the shared layer's retry, limit, metrics and secrecy rules.
* Model every BEA dataset. Rejected: each has its own appendix; NIPA (GDP) is what M0.12 names.

## Consequences

Four more adapters exist whose first real response may differ from the documentation in small ways
(BEA's `Metric_Name`/`METRIC_NAME`, the MKK list shape, EIA row fields); each fails with a named
`ProviderSchemaDrift` instead of guessing, and the owner steps say what to compare.

## Security/risk impact

No key is stored in the repo; `MKK_API_USER` is added to `.env.example` (empty). Credentials are never in
a URL where the provider allows a header, and where it does not (BEA, EIA) nothing records a URL.

## Migration/rollback

No schema change. New optional extra in `pyproject.toml` / `uv.lock`; registry entries for BEA, EIA and
MKK test changed from placeholders to real base URLs and limits (BEA, EIA enabled; Twelve Data, MKK,
yfinance stay disabled).

## Revisit trigger

The first approved account or key for any of them; a provider changing its published document.

## Verification sources

BEA user guide (April 20, 2026); `eia.gov/opendata/documentation.php` and `/faqs.php` (read 2026-11-03);
`twelvedata.com/docs/llms/introduction.md`, `market-data/time-series.md`, `advanced/api-usage.md`;
`apiportal.mkk.com.tr/products/6765bc408e6d51715bccf5a5/detail` and
`apigwdev.mkk.com.tr/api/vyk?openapi`; `borsaistanbul.com/en/data`; yfinance 1.7.0.
