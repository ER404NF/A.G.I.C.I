"""M1.19 logging specification + M1.6.4 secret redaction."""

from __future__ import annotations

import json
import logging

import pytest

from trading_platform.core import logging as tp_logging
from trading_platform.core.config import Settings
from trading_platform.core.logging import (
    LogEvent,
    SecretRedactionFilter,
    bind_log_context,
    configure_logging,
    log_event,
    redact_secret,
)


@pytest.fixture(autouse=True)
def _reset_logging_module_state():
    tp_logging._active_handler = None
    yield
    tp_logging._active_handler = None


def _make_record(**extra: object) -> logging.LogRecord:
    record = logging.LogRecord(
        name="trading_platform.auth.service",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="login succeeded",
        args=(),
        exc_info=None,
    )
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_json_formatter_includes_all_required_fields() -> None:
    record = _make_record(event=str(LogEvent.AUTH_LOGIN_SUCCEEDED), request_id="req-1")
    payload = json.loads(tp_logging.JsonFormatter().format(record))
    for field in (
        "timestamp",
        "level",
        "logger",
        "event",
        "message",
        "request_id",
        "user_id",
        "job_id",
        "worker_id",
        "duration_ms",
    ):
        assert field in payload
    assert payload["timestamp"].endswith("Z")
    assert payload["level"] == "INFO"
    assert payload["logger"] == "trading_platform.auth.service"
    assert payload["event"] == "auth.login.succeeded"
    assert payload["message"] == "login succeeded"
    assert payload["request_id"] == "req-1"


def test_json_formatter_defaults_missing_context_fields_to_null() -> None:
    record = _make_record()
    payload = json.loads(tp_logging.JsonFormatter().format(record))
    assert payload["event"] is None
    assert payload["request_id"] is None
    assert payload["user_id"] is None
    assert payload["job_id"] is None
    assert payload["worker_id"] is None
    assert payload["duration_ms"] is None


def test_human_formatter_shows_the_real_event_when_present() -> None:
    record = _make_record(event=str(LogEvent.AUTH_LOGIN_SUCCEEDED))
    formatted = tp_logging.HumanFormatter().format(record)
    assert "auth.login.succeeded" in formatted
    assert "login succeeded" in formatted


def test_human_formatter_placeholders_a_missing_event_attribute() -> None:
    record = _make_record()  # no `event` attribute at all
    formatted = tp_logging.HumanFormatter().format(record)
    assert " - " in formatted


def test_human_formatter_placeholders_a_none_event_value() -> None:
    record = _make_record(event=None)
    formatted = tp_logging.HumanFormatter().format(record)
    assert " - " in formatted


def test_get_current_request_id_is_none_outside_any_bound_context() -> None:
    assert tp_logging.get_current_request_id() is None


def test_redact_secret_never_reveals_value_or_presence() -> None:
    redacted_populated = redact_secret("hunter2")
    redacted_none = redact_secret(None)
    assert "hunter2" not in redacted_populated
    assert redacted_populated == redacted_none  # presence itself isn't distinguishable


def test_secret_redaction_filter_redacts_known_field_names() -> None:
    record = _make_record(password="hunter2", api_key="sk-live-abc", safe_field="keep-me")
    SecretRedactionFilter().filter(record)
    assert record.password == redact_secret("hunter2")
    assert record.api_key == redact_secret("sk-live-abc")
    assert record.safe_field == "keep-me"


def test_secret_redaction_filter_is_case_insensitive_on_field_name() -> None:
    record = _make_record(SessionId="abc123")
    SecretRedactionFilter().filter(record)
    assert record.SessionId == redact_secret("abc123")


@pytest.mark.parametrize(
    "field_name",
    [
        "password",
        "session_id",
        "session_token",  # M1.8's actual field name, not just M1.6.4's "session_id"
        "csrf_token",
        "api_key",
        "broker_token",
        "refresh_token",
        "authorization",
    ],
)
def test_secret_redaction_filter_redacts_every_m1_6_4_required_field(field_name: str) -> None:
    """M1.6.4 names 7 categories that must never be logged; only 2 of
    `_SECRET_FIELD_MARKERS`' 9 entries had a direct unit test before
    this — the rest were only exercised indirectly (or not at all),
    which would let a typo'd marker silently stop redacting a real
    secret category without any test failing."""

    record = _make_record(**{field_name: "super-secret-value"})
    SecretRedactionFilter().filter(record)
    assert getattr(record, field_name) == redact_secret("super-secret-value")


def test_log_event_puts_structured_fields_in_extra_not_message() -> None:
    logger = logging.getLogger("trading_platform.test.log_event")
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append  # type: ignore[method-assign]
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        log_event(logger, logging.INFO, LogEvent.JOB_ENQUEUED, "job enqueued", job_id="j-1")
    finally:
        logger.removeHandler(handler)

    assert len(records) == 1
    record = records[0]
    assert record.getMessage() == "job enqueued"
    assert record.event == "job.enqueued"
    assert record.job_id == "j-1"


def test_bind_log_context_sets_then_resets_request_id() -> None:
    with bind_log_context(request_id="req-42"):
        record = _make_record()
        tp_logging._ContextInjectingFilter().filter(record)
        assert record.request_id == "req-42"

    record_after = _make_record()
    tp_logging._ContextInjectingFilter().filter(record_after)
    assert record_after.request_id is None


def test_all_m1_19_2_required_event_families_are_present() -> None:
    required = {
        "app.starting",
        "app.started",
        "app.stopping",
        "db.connected",
        "db.connection_failed",
        "auth.login.succeeded",
        "auth.login.failed",
        "auth.logout",
        "auth.session.expired",
        "csrf.rejected",
        "job.enqueued",
        "job.claimed",
        "job.succeeded",
        "job.failed",
        "job.requeued",
        "http.request.completed",
        "http.request.failed",
        "ws.connected",
        "ws.disconnected",
        "config.validation_failed",
        "security.rate_limit_triggered",
        # Beyond M1.19.2's original 21 — added for M1.52's "telemetry
        # exporter down -> business app remains functional" failure
        # mode, which needs its own loggable event family.
        "telemetry.configuration_failed",
        "telemetry.shutdown_failed",
    }
    assert {event.value for event in LogEvent} == required


def test_configure_logging_installs_exactly_one_handler(tmp_path) -> None:
    settings = Settings(
        _env_file=None,
        postgres_password_file=_write(tmp_path, "postgres_password", "x"),
        data_root=_repo_root() / "data",
        data_source_config=_repo_root() / "config" / "data_sources.yaml",
        app_env="test",
    )
    root = logging.getLogger()
    before = set(root.handlers)

    configure_logging(settings)
    installed = set(root.handlers) - before
    assert len(installed) == 1
    added_handler = installed.pop()

    configure_logging(settings)  # idempotent: no new handler
    assert set(root.handlers) - before == {added_handler}

    root.removeHandler(added_handler)


def test_configure_logging_force_replaces_handler(tmp_path) -> None:
    settings = Settings(
        _env_file=None,
        postgres_password_file=_write(tmp_path, "postgres_password", "x"),
        data_root=_repo_root() / "data",
        data_source_config=_repo_root() / "config" / "data_sources.yaml",
        app_env="test",
    )
    root = logging.getLogger()
    before = set(root.handlers)

    configure_logging(settings)
    first = (set(root.handlers) - before).pop()
    configure_logging(settings, force=True)
    second = (set(root.handlers) - before).pop()

    assert first is not second
    root.removeHandler(second)


def test_development_uses_human_formatter_otherwise_json(tmp_path) -> None:
    common = {
        "_env_file": None,
        "postgres_password_file": _write(tmp_path, "postgres_password", "x"),
        "data_root": _repo_root() / "data",
        "data_source_config": _repo_root() / "config" / "data_sources.yaml",
    }
    root = logging.getLogger()

    dev_settings = Settings(**common, app_env="development")
    configure_logging(dev_settings, force=True)
    dev_handler = root.handlers[-1]
    assert isinstance(dev_handler.formatter, tp_logging.HumanFormatter)
    root.removeHandler(dev_handler)
    tp_logging._active_handler = None

    test_settings = Settings(**common, app_env="test")
    configure_logging(test_settings, force=True)
    test_handler = root.handlers[-1]
    assert isinstance(test_handler.formatter, tp_logging.JsonFormatter)
    root.removeHandler(test_handler)


def _write(tmp_path, name: str, content: str):
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


def _repo_root():
    from pathlib import Path

    return Path(__file__).resolve().parents[5]
