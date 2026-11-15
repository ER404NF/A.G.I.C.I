"""M1.17: the single error envelope every API error uses."""

import pytest
from pydantic import ValidationError

from trading_platform.api.errors import (
    DEFAULT_HTTP_STATUS,
    ApiError,
    ErrorBody,
    ErrorCode,
    ErrorEnvelope,
    internal_error_envelope,
)


def test_all_initial_error_codes_are_present() -> None:
    required = {
        "AUTH_REQUIRED",
        "AUTH_FORBIDDEN",
        "AUTH_INVALID_CREDENTIALS",
        "AUTH_SESSION_EXPIRED",
        "CSRF_INVALID",
        "VALIDATION_ERROR",
        "RESOURCE_NOT_FOUND",
        "CONFLICT",
        "RATE_LIMITED",
        "JOB_NOT_FOUND",
        "INTERNAL_ERROR",
        "SERVICE_UNAVAILABLE",
    }
    # M1's set is a floor; later milestones add codes deliberately (M3.12.5, M6.195, M7.84).
    later = {
        "WATCHLIST_VERSION_CONFLICT",
        "CHART_LAYOUT_VERSION_CONFLICT",
        "DRAWING_VERSION_CONFLICT",
    }
    assert {code.value for code in ErrorCode} == required | later


def test_every_error_code_has_a_default_http_status() -> None:
    assert set(DEFAULT_HTTP_STATUS) == set(ErrorCode)
    assert all(400 <= status < 600 for status in DEFAULT_HTTP_STATUS.values())


def test_error_envelope_matches_spec_json_shape() -> None:
    error = ApiError(ErrorCode.AUTH_INVALID_CREDENTIALS, "Invalid credentials")
    envelope = error.to_envelope(request_id="req-1")
    assert envelope.model_dump() == {
        "error": {
            "code": "AUTH_INVALID_CREDENTIALS",
            "message": "Invalid credentials",
            "request_id": "req-1",
            "details": None,
        }
    }


def test_api_error_uses_the_default_status_for_its_code() -> None:
    assert ApiError(ErrorCode.RESOURCE_NOT_FOUND, "not found").status_code == 404
    assert ApiError(ErrorCode.RATE_LIMITED, "slow down").status_code == 429


def test_api_error_status_code_can_be_overridden() -> None:
    error = ApiError(ErrorCode.VALIDATION_ERROR, "bad input", status_code=400)
    assert error.status_code == 400


def test_api_error_scrubs_secret_like_fields_from_details() -> None:
    error = ApiError(
        ErrorCode.AUTH_INVALID_CREDENTIALS,
        "Invalid credentials",
        details={"password": "hunter2", "attempted_email": "user@example.com"},
    )
    assert error.details == {
        "password": "<redacted>",
        "attempted_email": "user@example.com",
    }


def test_api_error_details_default_to_none_when_empty() -> None:
    assert ApiError(ErrorCode.INTERNAL_ERROR, "oops", details={}).details is None
    assert ApiError(ErrorCode.INTERNAL_ERROR, "oops").details is None


def test_internal_error_envelope_never_echoes_exception_content() -> None:
    envelope = internal_error_envelope(request_id="req-2")
    assert envelope.error.code == ErrorCode.INTERNAL_ERROR
    assert "traceback" not in envelope.error.message.lower()
    assert envelope.error.details is None
    assert envelope.error.request_id == "req-2"


def test_error_body_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        ErrorBody.model_validate(
            {
                "code": "INTERNAL_ERROR",
                "message": "x",
                "request_id": None,
                "details": None,
                "stack_trace": "leaked",
            }
        )


def test_error_envelope_rejects_unknown_top_level_fields() -> None:
    with pytest.raises(ValidationError):
        ErrorEnvelope.model_validate(
            {
                "error": {"code": "INTERNAL_ERROR", "message": "x"},
                "extra_top_level_field": True,
            }
        )
