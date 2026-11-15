"""BEA data API client (M0.12; BEA API user guide, April 20, 2026 edition).

One URI, GET only, ``UserID`` + ``method`` on every call. The key travels in the query string, so
nothing here puts a URL or an httpx error message into an exception, a metric or a health result.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import httpx
from pydantic import ValidationError

from trading_platform.data_sources.errors import SafeProviderError
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.http import NO_RETRY, ProviderHttp, RetryPolicy
from trading_platform.data_sources.providers.bea.models import (
    BeaDataset,
    BeaError,
    BeaNipaResults,
    split_results,
)
from trading_platform.data_sources.rate_limit import TokenBucketRateLimiter
from trading_platform.data_sources.raw_model import ProviderSchemaDrift
from trading_platform.data_sources.retry import RETRYABLE_STATUS_CODES, parse_retry_after

BASE_URL = "https://apps.bea.gov/api/data"

#: BEA publishes three limits: 100 requests, 100 MB and 30 errors per minute. The requests limit is
#: respected here with headroom; the data-volume and error limits are kept by asking for explicit
#: years (never ALL/X) and by not retrying errors.
BEA_SAFE_REQUESTS_PER_MINUTE = 80

#: The guide asks clients to pause for the throttle timeout (about a minute) rather than retry, so a
#: 429 is returned to the caller as ``BeaThrottled`` and is not retried inside the request.
BEA_RETRY_POLICY = RetryPolicy(retry_statuses=RETRYABLE_STATUS_CODES - {429})

#: ``APIErrorCode`` 7 is "Request Denied - exceeded Requests per minute quota" in the guide's
#: example.
THROTTLE_ERROR_CODE = "7"
DEFAULT_THROTTLE_SECONDS = 60.0

NIPA_FREQUENCIES = frozenset({"A", "Q", "M"})
MIN_YEAR, MAX_YEAR = 1900, 2100


class BeaApiError(SafeProviderError):
    """BEA answered, but with an error (invalid UserID, bad parameters, no data for the request)."""

    def __init__(self, code: str, description: str) -> None:
        self.code = code
        self.description = description
        super().__init__(f"BEA error {code}: {description}")


class BeaThrottled(BeaApiError):
    """BEA's own throttle (HTTP 429, or API error 7): wait ``retry_after_seconds`` before asking."""

    def __init__(self, retry_after_seconds: float, description: str = "request throttled") -> None:
        self.retry_after_seconds = retry_after_seconds
        super().__init__(THROTTLE_ERROR_CODE, description)


class BeaRestClient:
    def __init__(
        self,
        user_id: str,
        *,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        http: ProviderHttp | None = None,
    ) -> None:
        if not user_id or not user_id.strip():
            raise ValueError("user_id must not be empty (M0.12: a free registered key)")
        self._user_id = user_id
        self._base_url = base_url
        self._client = (
            http
            if http is not None
            else ProviderHttp(
                provider="bea",
                transport=transport,
                rate_limiter=TokenBucketRateLimiter(BEA_SAFE_REQUESTS_PER_MINUTE),
                retry=BEA_RETRY_POLICY,
            )
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> BeaRestClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- one call --------------------------------------------------------------------------------
    def _call(
        self, method: str, params: dict[str, str] | None = None, *, retry: RetryPolicy | None = None
    ) -> dict[str, Any]:
        query = {
            "UserID": self._user_id,
            "method": method,
            "ResultFormat": "JSON",
            **(params or {}),
        }
        response = self._client.get(self._base_url, params=query, retry=retry)
        if response.status_code == 429:
            advised = parse_retry_after(response.headers)
            raise BeaThrottled(advised if advised is not None else DEFAULT_THROTTLE_SECONDS)
        if response.status_code >= 400:
            # an httpx message would carry the URL and so the key
            raise BeaApiError("HTTP", f"HTTP {response.status_code}")
        try:
            body = response.json()
        except ValueError as exc:
            raise BeaApiError("PARSE", "the response is not JSON") from exc
        error, results = split_results(body)
        if error is not None:
            self._raise(error)
        return results

    @staticmethod
    def _raise(error: BeaError) -> None:
        if error.APIErrorCode == THROTTLE_ERROR_CODE:
            raise BeaThrottled(DEFAULT_THROTTLE_SECONDS, error.APIErrorDescription)
        raise BeaApiError(error.APIErrorCode, error.APIErrorDescription)

    # -- metadata --------------------------------------------------------------------------------
    def get_dataset_list(self) -> list[BeaDataset]:
        results = self._call("GETDATASETLIST")
        try:
            return [BeaDataset.model_validate(d) for d in results["Dataset"]]
        except (KeyError, TypeError) as exc:
            raise BeaApiError("PARSE", "GetDatasetList returned no Dataset list") from exc
        except ValidationError as exc:
            raise ProviderSchemaDrift("bea", "GetDatasetList", exc) from None

    def get_parameter_list(self, dataset: str) -> list[dict[str, Any]]:
        results = self._call("GETPARAMETERLIST", {"DatasetName": dataset})
        return list(results.get("Parameter", []))

    def get_parameter_values(self, dataset: str, parameter: str) -> list[dict[str, Any]]:
        results = self._call(
            "GETPARAMETERVALUES", {"DatasetName": dataset, "ParameterName": parameter}
        )
        return list(results.get("ParamValue", []))

    # -- data ------------------------------------------------------------------------------------
    def get_nipa(
        self, table_name: str, *, frequency: Sequence[str], years: Sequence[int]
    ) -> BeaNipaResults:
        """NIPA ``GetData`` for one table.

        Explicit years only: the guide warns that ``ALL`` and ``X`` return very large results and
        recommends limiting them, so they are not offered.
        """

        if not table_name or not table_name.replace("_", "").isalnum():
            raise ValueError("table_name must be a NIPA table identifier such as T10101")
        unknown = set(frequency) - NIPA_FREQUENCIES
        if not frequency or unknown:
            raise ValueError("frequency must be a non-empty list of A, Q and/or M")
        if not years or not all(
            type(year) is int and MIN_YEAR <= year <= MAX_YEAR for year in years
        ):
            raise ValueError("years must list explicit year numbers (ALL/X are not used)")
        results = self._call(
            "GETDATA",
            {
                "DatasetName": "NIPA",
                "TableName": table_name,
                "Frequency": ",".join(frequency),
                "Year": ",".join(str(year) for year in years),
            },
        )
        try:
            return BeaNipaResults.model_validate(results)
        except ValidationError as exc:
            raise ProviderSchemaDrift("bea", "GetData NIPA Results", exc) from None

    # -- health (M0.37) --------------------------------------------------------------------------
    def health(self) -> ProviderHealth:
        """GetDatasetList: the lightest documented call (no data volume), one request, no retry."""

        def ping() -> None:
            self._call("GETDATASETLIST", retry=NO_RETRY)

        return self._client.health(ping)
