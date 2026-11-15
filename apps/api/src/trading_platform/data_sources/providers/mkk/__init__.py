"""
MKK API Portal — free test/development path for KAP data (M0.25), and the KAP production API $0
blocker (M0.26).

Source: spec/milestones/M00.md M0.25-M0.26.

M0.25: MKK's API Portal (`https://apiportal.mkk.com.tr/`) provides a free test environment with 12
documented KAP data-publication services. Good for building the adapter *contract* even without
production rights.

Update 2026-11-03: the earlier scope note here ("no endpoint URL pattern or response schema, nothing
to fetch-and-confirm") was wrong. MKK publishes the OpenAPI 3.0.3 specification of the test gateway
("KAP VYK API", version 0.0.1-apinizer-337-07a3583) without login:
https://apiportal.mkk.com.tr/products/6765bc408e6d51715bccf5a5/detail links to
https://apigwdev.mkk.com.tr/api/vyk?openapi (and ?swagger for the 2.0 form). It lists eleven GET
operations named exactly like the services above, HTTP Basic authentication, and the portal states
the Free plan's throttle: 6 calls a minute. `rest.py` is a client built from it, `models.py` its
strict models, and a copy of the document is the fixture the contract tests compare with. The 12th
service M0.25 counts does not exist in the document (eleven names, as the enum has).

What is still unverified is every response body (no approved account exists, OWNER-ACTIONS #2f) and
which credential pair the portal issues for Basic authentication.

M0.26: the production KAP data-publishing REST feed requires a signed BIST data-distribution
agreement + MKK authorization + IP allowlisting — it must NEVER be marked free-production-ready
merely because the MKK API Portal *test* environment is free. `KAP_PRODUCTION_REGISTRY_STATE` below
is the exact registry entry M0.26 specifies, ready for M0.29's provider registry to consume.
"""

from __future__ import annotations

from enum import StrEnum

from trading_platform.data_sources.availability import DataAvailabilityClass

API_PORTAL_URL = "https://apiportal.mkk.com.tr/"

#: M0.25 account-setup checklist, in order.
ACCOUNT_SETUP_STEPS = (
    "Create MKK API Portal user account.",
    "Wait for account approval.",
    "Create an application.",
    "Obtain API Key.",
    "Subscribe/register for the KAP API product to test.",
    "Store key as MKK_API_KEY.",
)


class MkkKapService(StrEnum):
    """M0.25's 12 documented KAP data-publication services."""

    DISCLOSURES = "disclosures"
    DISCLOSURE_DETAIL = "disclosureDetail"
    DOWNLOAD_ATTACHMENT = "downloadAttachment"
    LAST_DISCLOSURE_INDEX = "lastDisclosureIndex"
    MEMBERS = "members"
    MEMBER_DETAIL = "memberDetail"
    FUNDS = "funds"
    FUND_DETAIL = "fundDetail"
    MEMBER_SECURITIES = "memberSecurities"
    BLOCKED_DISCLOSURES = "blockedDisclosures"
    CA_EVENT_STATUS = "caEventStatus"


TEST_PORTAL_AVAILABILITY = DataAvailabilityClass.OFFICIAL_API_DATA

#: M0.26's exact registry entry — the production feed is blocked at $0
#: regardless of the free test portal, until a real distribution agreement
#: exists. Consumed as data by the provider registry (M0.29), not code logic.
KAP_PRODUCTION_REGISTRY_STATE = {
    "mkk_kap_prod": {
        "cost_tier": "contract_required",
        "enabled_by_default": False,
        "zero_budget_compatible": False,
        "reason": "BIST_DATA_DISTRIBUTION_AGREEMENT_REQUIRED",
    }
}
