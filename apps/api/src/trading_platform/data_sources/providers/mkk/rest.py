"""Client for the MKK "KAP VYK API" development gateway (M0.25).

Built from the OpenAPI document MKK publishes without login (see ``models.py``): base
``https://apigwdev.mkk.com.tr/api/vyk``, HTTP Basic authentication, eleven GET operations whose
names are exactly the services M0.25 lists, and the portal's "Free" plan: throttling at 6 calls a
minute. The adapter limits itself to 5.

This is the TEST gateway. The production feed needs a data-distribution agreement with Borsa
Istanbul, MKK authorization and an IP allowlist (M0.26), and is not what this client talks to.

NOT verified: no call has been made, because the portal account needs MKK's approval (M0.25 steps
1-6, OWNER-ACTIONS #2f). Which credential pair the portal issues for Basic authentication is not
documented in the specification; the client takes a user name and a key and sends them as Basic
credentials, and the first approved account settles the naming. The credentials are in a header, so
no URL, error or metric here carries them.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

import httpx

from trading_platform.data_sources.errors import SafeProviderError
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.http import NO_RETRY, ProviderHttp, RetryPolicy
from trading_platform.data_sources.providers.mkk.models import (
    CaProcessStatus,
    DetailResponse,
    DisclosureDetail,
    DisclosureInfo,
    FundInfo,
    LastDisclosureIndex,
    MemberInfo,
    MemberSecuritiesResponse,
    VykError,
    parse_items,
    parse_one,
)
from trading_platform.data_sources.rate_limit import TokenBucketRateLimiter
from trading_platform.data_sources.retry import RETRYABLE_STATUS_CODES, parse_retry_after

BASE_URL = "https://apigwdev.mkk.com.tr/api/vyk"

#: The portal's Free plan: "Throttling for 6 calls per min". The adapter stays at 5.
MKK_FREE_PLAN_CALLS_PER_MINUTE = 6
MKK_SAFE_CALLS_PER_MINUTE = 5
#: A 429 is the throttle; waiting it out is the caller's decision, so it is not retried in place.
MKK_RETRY_POLICY = RetryPolicy(retry_statuses=RETRYABLE_STATUS_CODES - {429})

#: ``disclosures`` returns "the first 50 disclosures" from the index given (the spec's description).
DISCLOSURES_PER_PAGE = 50

_INDEX = re.compile(r"^\d{1,15}$")  # the spec's pattern for disclosureIndex
_FILE_TYPE = re.compile(r"^(html|data)$")  # the spec's (html|data)
# an id never starts with a dot: ".." in a path would be resolved by the client as a step up
_ID = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63}$")


class MkkApiError(SafeProviderError):
    """The gateway answered with an error (400/500 carry ``VykErrorResponse``) or was throttled."""

    def __init__(
        self,
        status: int | str,
        message: str,
        code: str | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        self.status = status
        self.code = code
        self.message = message
        self.retry_after_seconds = retry_after_seconds
        super().__init__(f"mkk error {status}{f' ({code})' if code else ''}: {message}")


def basic_header(username: str, key: str) -> dict[str, str]:
    token = base64.b64encode(f"{username}:{key}".encode()).decode("ascii")
    return {"Authorization": f"Basic {token}"}


class MkkRestClient:
    def __init__(
        self,
        username: str,
        api_key: str,
        *,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        http: ProviderHttp | None = None,
    ) -> None:
        if not username.strip() or not api_key.strip():
            raise ValueError("a user name and a key are both required (M0.25: MKK_API_KEY)")
        self._headers = basic_header(username, api_key)
        self._base_url = base_url.rstrip("/")
        self._client = (
            http
            if http is not None
            else ProviderHttp(
                provider="mkk_test",
                transport=transport,
                rate_limiter=TokenBucketRateLimiter(MKK_SAFE_CALLS_PER_MINUTE, capacity=2),
                retry=MKK_RETRY_POLICY,
            )
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> MkkRestClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- one call --------------------------------------------------------------------------------
    def _get(
        self,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        retry: RetryPolicy | None = None,
    ) -> httpx.Response:
        response = self._client.get(
            f"{self._base_url}/{path.lstrip('/')}",
            params=dict(params or {}),
            headers=self._headers,
            retry=retry,
        )
        if response.status_code >= 400:
            raise self._error(response)
        return response

    @staticmethod
    def _error(response: httpx.Response) -> MkkApiError:
        message, code = f"HTTP {response.status_code}", None
        try:
            body = VykError.model_validate(response.json())
            message, code = body.message or message, body.code
        except (ValueError, TypeError):
            pass
        message = message[:300]
        retry = parse_retry_after(response.headers) if response.status_code == 429 else None
        return MkkApiError(response.status_code, message, code, retry)

    def _json(self, path: str, params: Mapping[str, Any] | None = None) -> Any:
        try:
            return self._get(path, params).json()
        except ValueError as exc:
            raise MkkApiError("PARSE", "the response is not JSON") from exc

    # -- the eleven operations of the specification -----------------------------------------------
    def members(self) -> list[MemberInfo]:
        return parse_items(MemberInfo, self._json("members"), "members")

    def member_securities(self) -> list[MemberSecuritiesResponse]:
        body = self._json("memberSecurities")
        return parse_items(MemberSecuritiesResponse, body, "memberSecurities")

    def member_detail(self, member_id: str) -> DetailResponse:
        self._check_id(member_id)
        return parse_one(DetailResponse, self._json(f"memberDetail/{member_id}"), "memberDetail")

    def last_disclosure_index(self) -> LastDisclosureIndex:
        body = self._json("lastDisclosureIndex")
        return parse_one(LastDisclosureIndex, body, "lastDisclosureIndex")

    def funds(
        self,
        *,
        fund_state: Sequence[str] | None = None,
        fund_class: Sequence[str] | None = None,
        fund_type: Sequence[str] | None = None,
    ) -> list[FundInfo]:
        params: dict[str, Any] = {}
        for name, values in (
            ("fundState", fund_state),
            ("fundClass", fund_class),
            ("fundType", fund_type),
        ):
            if values:
                params[name] = list(values)
        return parse_items(FundInfo, self._json("funds", params), "funds")

    def fund_detail(self, fund_id: str) -> DetailResponse:
        self._check_id(fund_id)
        return parse_one(DetailResponse, self._json(f"fundDetail/{fund_id}"), "fundDetail")

    def disclosures(
        self,
        disclosure_index: str,
        *,
        disclosure_types: str | None = None,
        disclosure_class: str | None = None,
        company_ids: Sequence[str] | None = None,
    ) -> list[DisclosureInfo]:
        """The first 50 disclosures from ``disclosure_index`` on (the specification's wording)."""

        if not _INDEX.match(disclosure_index):
            raise ValueError("disclosure_index must be 1-15 digits")
        params: dict[str, Any] = {"disclosureIndex": disclosure_index}
        if disclosure_types:
            params["disclosureTypes"] = disclosure_types
        if disclosure_class:
            params["disclosureClass"] = disclosure_class
        if company_ids:
            params["companyId"] = list(company_ids)
        return parse_items(DisclosureInfo, self._json("disclosures", params), "disclosures")

    def iter_disclosures(
        self,
        start_index: str,
        *,
        max_pages: int = 20,
        disclosure_types: str | None = None,
        disclosure_class: str | None = None,
        company_ids: Sequence[str] | None = None,
    ) -> Iterator[DisclosureInfo]:
        """Disclosures from ``start_index`` on, page after page (50 a page), oldest first.

        The next page starts one after the last index of the page before. It stops at a page with
        fewer than 50 rows, an empty page, a row without an index, or ``max_pages`` pages: with six
        calls a minute on the free plan a runaway loop would be slow and rude, so the bound is
        explicit and low.
        """

        index = start_index
        for _ in range(max_pages):
            page = self.disclosures(
                index,
                disclosure_types=disclosure_types,
                disclosure_class=disclosure_class,
                company_ids=company_ids,
            )
            yield from page
            last = page[-1].disclosureIndex if page else None
            if len(page) < DISCLOSURES_PER_PAGE or last is None or not _INDEX.match(last):
                return
            index = str(int(last) + 1)

    def disclosure_detail(
        self, disclosure_index: str, *, file_type: str, sub_report: str | None = None
    ) -> DisclosureDetail:
        if not _INDEX.match(disclosure_index):
            raise ValueError("disclosure_index must be 1-15 digits")
        if not _FILE_TYPE.match(file_type):
            raise ValueError("file_type must be html or data")
        params: dict[str, Any] = {"fileType": file_type}
        if sub_report:
            params["subReportList"] = sub_report
        body = self._json(f"disclosureDetail/{disclosure_index}", params)
        return parse_one(DisclosureDetail, body, "disclosureDetail")

    def disclosure_detail_raw(
        self, disclosure_index: str, *, file_type: str = "data"
    ) -> tuple[bytes, DisclosureDetail]:
        """The detail together with the exact bytes received, for the immutable raw store."""

        if not _INDEX.match(disclosure_index):
            raise ValueError("disclosure_index must be 1-15 digits")
        if not _FILE_TYPE.match(file_type):
            raise ValueError("file_type must be html or data")
        response = self._get(f"disclosureDetail/{disclosure_index}", {"fileType": file_type})
        try:
            body = response.json()
        except ValueError as exc:
            raise MkkApiError("PARSE", "the response is not JSON") from exc
        return response.content, parse_one(DisclosureDetail, body, "disclosureDetail")

    def download_attachment(self, attachment_id: str) -> bytes:
        """An attachment exactly as the gateway sends it (the spec: binary)."""

        self._check_id(attachment_id)
        return self._get(f"downloadAttachment/{attachment_id}").content

    def ca_event_status(self, process_ref_id: str) -> list[CaProcessStatus]:
        if not process_ref_id.strip():
            raise ValueError("process_ref_id must not be empty")
        body = self._json("caEventStatus", {"processRefId": process_ref_id})
        return parse_items(CaProcessStatus, body, "caEventStatus")

    def blocked_disclosures(self) -> Any:
        """Disclosures KAP has closed to access. The specification declares an object with no
        properties, so the body is returned as it came."""

        return self._json("blockedDisclosures")

    @staticmethod
    def _check_id(value: str) -> None:
        if not _ID.match(value):
            raise ValueError("an id must be 1-64 letters, digits, '_' or '-' (dots inside only)")

    # -- health (M0.37) --------------------------------------------------------------------------
    def health(self) -> ProviderHealth:
        """``lastDisclosureIndex``: the smallest answer the gateway offers (one call of the six a
        minute), no retry (M0.37: the MKK test portal is checked on demand)."""

        def ping() -> None:
            self._get("lastDisclosureIndex", retry=NO_RETRY)

        return self._client.health(ping)
