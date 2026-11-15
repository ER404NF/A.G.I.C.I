`multi_currency_sdmx.json` is **constructed** from the documented SDMX
2.1 JSON standard, not captured from a live ECB Data Portal response —
live reverification attempts on 2026-09-13 returned HTTP 503 from both a
live series query and the ECB's own API documentation page (see
`providers/ecb/__init__.py`). Spot-check this fixture's shape against a
real response before relying on the parser in production.
