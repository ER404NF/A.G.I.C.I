# Runbook --- manual KAP (BIST) company import

KAP is a MANUAL source (ADR-0017): the application never fetches it. The KAP page lists BIST
company/current codes; it is not a guarantee of every tradable security class or structured product.
Unattended scraping and redistribution rights are unverified, so nothing automates this.

## Steps

1. Open the official page (`https://www.kap.org.tr/en/bist-sirketler`) in a browser.
2. Either save the page as HTML, or copy the table into a CSV with exactly these columns:

   ```
   code,company_name,province,audit_company
   ```

   Save it as UTF-8 (Turkish letters must survive: `İ ı Ş ş Ğ ğ Ü ü Ö ö Ç ç`).
3. Keep the original somewhere outside the public web root. The import stores its own hashed copy
   under `data/raw/instrument_master/kap_bist_companies/YYYY/MM/DD/` and never overwrites it.
4. Check first:

   ```bash
   trading-platform instrument-master import-kap-csv --file ./companies.csv --dry-run
   # or for a saved page:
   trading-platform instrument-master import-kap --file ./bist-sirketler.html --dry-run
   ```

5. Read the plan: `creates`/`updates`/`candidates`/`warnings`. If the record count changed abruptly
   (more than 20% by default) the snapshot is REJECTED: stop and review, do not force it.
6. Apply by running the same command without `--dry-run`. Identical bytes are a no-op.
7. Review symbol-change candidates (`instrument-reconciliation.md`).

## What is imported

- Each valid row becomes a BIST instrument on venue `XIST` (Borsa Istanbul, country `TR`),
  classified as common equity at confidence 0.70 with a `KAP_COMPANY_DIRECTORY_ROW` warning (a
  directory-derived label, not a verified one).
- Codes must be 3-6 upper-case ASCII letters/digits; anything else is counted as unparsable, and more
  than 5% unparsable rows rejects the whole snapshot.
- HTML is parsed as data only (scripts and styles are ignored, nothing is rendered). A page with no
  table containing `Code` and `Company Name` columns (an error/challenge page, a redesign) fails
  closed with `SCHEMA_MISMATCH`.
- Turkish names are stored exactly as written; search folds them (`sise` finds `ŞİŞE ...`).

## Cadence

Weekly during the prototype. `trading-platform doctor` reports the snapshot age and flags one older
than 14 days.
