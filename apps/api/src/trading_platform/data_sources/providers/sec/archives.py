"""M0.8.7 Bulk archives.

Use bulk ZIPs when initializing large local datasets instead of issuing
tens of thousands of individual calls (spec/milestones/M00.md M0.8.7).

Downloading and extracting these archives is a background/batch job, not
a request-time operation, and depends on the local data-lake layout
(M0.31/M0.32) that a later M00 task establishes. This module only
publishes the known-good URLs for now; the download/extract job is
deferred to that later task rather than half-implemented against a data
lake that does not exist yet.
"""

from trading_platform.data_sources.providers.sec.fair_access import WWW_BASE_URL

COMPANY_FACTS_ARCHIVE_URL = f"{WWW_BASE_URL}/Archives/edgar/daily-index/xbrl/companyfacts.zip"
SUBMISSIONS_ARCHIVE_URL = f"{WWW_BASE_URL}/Archives/edgar/daily-index/bulkdata/submissions.zip"
