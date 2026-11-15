"""SEC EDGAR adapter — company filings and structured fundamentals.

Source: spec/milestones/M00.md M0.8 (SEC EDGAR).

M0.8.1 Why selected: SEC EDGAR is the primary $0 source for US public-
company filings. `data.sec.gov` REST APIs require no API key, only a
declared User-Agent (M0.8.2). SEC's current maximum automated request
rate is 10 requests/second; this adapter self-limits to 8/sec with a
burst of 8 to keep a safety margin (M0.8.11).

Reverified 2026-09-13 against https://www.sec.gov/os/webmaster-faq and
https://www.sec.gov/search-filings/edgar-application-programming-interfaces
(REV-SEC): the 10 req/sec fair-access limit, the required User-Agent
format ("Sample Company Name AdminContact@domain.com"), and the
`/submissions/CIK##########.json` and
`/api/xbrl/companyfacts/CIK##########.json` endpoint URL patterns all
still match this milestone's research-time assumptions.
"""
