# ADR-0017 --- KAP (BIST) is a manual snapshot at $0

Status: Accepted

Date: 2026-09-21

## Context

The official KAP company page lists BIST company codes, but unattended scraping and redistribution rights are unverified, and the M0 production KAP API constraints remain binding. The page is a company/current-code directory, not a complete list of every tradable security class.

## Source requirements

`spec/milestones/M03.md` M3.2.8-M3.2.10, M3.8.3, M3.13, M3.14.

## Decision

Default mode is MANUAL_SNAPSHOT: a person saves the page or copies the table to `code,company_name,province,audit_company`, then runs `instrument-master import-kap` / `import-kap-csv`. The file is treated as untrusted data (standard-library HTML parsing, no scripts, never rendered), passes the same anomaly gates (a 20% count collapse aborts), and rows are staged as BIST (`XIST`) common equity at confidence 0.70 with an explicit "company directory" caveat. No automated KAP fetch exists.

## Consequences

Turkish coverage depends on a person refreshing the snapshot (weekly target; doctor flags a stale one). Structured products and other security classes are not covered until a source for them exists.
