# Physical exposure: task packets

Owner-directed prototype (ADR-0105). Worked through one at a time, in this order.

| # | Packet | Done when |
|---|---|---|
| PE-1 | Source readers for EPA, USGS, NWS and NHC: pure functions from bytes to checked records | Unit tests on small saved samples, including odd owner text and broken files |
| PE-2 | Storage: migration and tables for sources, facilities, events, footprints, holdings and matches | Upgrade works from empty and from `a1c3e5f70033` with data kept; downgrade works |
| PE-3 | Collector with fixed public rules | Requests are identical with and without holdings; same data twice stores nothing new |
| PE-4 | Holdings, owner suggestions and matches | Nothing is linked without a confirmation; undo keeps the record |
| PE-5 | Exposure calculation, `as_of` and evidence labels | Observed and reconstructed never mixed silently |
| PE-6 | API routes and report (HTML and CSV) | Owner-only, CSRF on every change, holdings never in an address |
| PE-7 | Page: events, map, table, filters, holdings, matches, report | Everything on the map is in the table; empty, loading, stale and error states |
| PE-8 | Severe weather and storms (stage 2) | Same page and calculation; cone never used |
| PE-9 | Replay of two past earthquakes, all checks, documents | Numbers recorded in `docs/evidence/physical-exposure.md` |
