# Data source README for future coding agents

Source: `spec/milestones/M00.md` M0.48 (no task packet).

BEFORE ADDING OR FETCHING ANY EXTERNAL DATA:

1. Read `/config/data_sources.yaml`.
2. Use an existing provider adapter if one exists.
3. If the required data has no free provider, fail explicitly.
4. Do not scrape an undocumented source as an automatic workaround.
5. Every normalized record must include provider/provenance fields.
6. Historical backtests must use information-availability timestamps.

## Provider docs

- [alpaca.md](providers/alpaca.md)
- [sec.md](providers/sec.md)
- [fred.md](providers/fred.md)
- [bls.md](providers/bls.md)
- [bea.md](providers/bea.md)
- [eia.md](providers/eia.md)
- [us_treasury.md](providers/us_treasury.md)
- [ecb.md](providers/ecb.md)
- [frankfurter.md](providers/frankfurter.md)
- [twelve_data.md](providers/twelve_data.md)
- [coinbase.md](providers/coinbase.md)
- [gdelt.md](providers/gdelt.md)
- [federal_reserve.md](providers/federal_reserve.md)
- [kap.md](providers/kap.md)
- [borsa_istanbul.md](providers/borsa_istanbul.md)
- [yfinance_research.md](providers/yfinance_research.md)
- [manual_import.md](providers/manual_import.md)

See also: [docs/architecture/data-boundaries.md](../architecture/data-boundaries.md)
(the layering rule these adapters exist to enforce),
[docs/architecture/data-source-policy.md](../architecture/data-source-policy.md)
(DO/DON'T), [docs/architecture/m0-summary.md](../architecture/m0-summary.md)
(priority/limitations/references/final decision), and
[docs/evidence/M0-GO-NO-GO.md](../evidence/M0-GO-NO-GO.md) (completion gate).
