"""Structured logging: JSON output, event families, secret redaction.

Source: spec/milestones/M01.md, M1.19 (Logging specification) and M1.6.4
(secret redaction). Also provides the context-variable plumbing M1.18
("bind ID to logging context") needs — the actual *binding* call sites
(request-ID middleware, job worker loop) don't exist yet and belong to
those modules, not here.

``configure_logging(settings)`` is called exactly once from
``main.py``'s ``create_app`` (M1.5.3, step 2: "configure logging once").
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar, Token
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from trading_platform.core.config import Settings

# --- M1.19.2 required event families -----------------------------------


class LogEvent(StrEnum):
    """Required event names (M1.19.2). Use these, not ad hoc strings."""

    APP_STARTING = "app.starting"
    APP_STARTED = "app.started"
    APP_STOPPING = "app.stopping"
    DB_CONNECTED = "db.connected"
    DB_CONNECTION_FAILED = "db.connection_failed"
    AUTH_LOGIN_SUCCEEDED = "auth.login.succeeded"
    AUTH_LOGIN_FAILED = "auth.login.failed"
    AUTH_LOGOUT = "auth.logout"
    AUTH_SESSION_EXPIRED = "auth.session.expired"
    CSRF_REJECTED = "csrf.rejected"
    JOB_ENQUEUED = "job.enqueued"
    JOB_CLAIMED = "job.claimed"
    JOB_SUCCEEDED = "job.succeeded"
    JOB_FAILED = "job.failed"
    JOB_REQUEUED = "job.requeued"
    HTTP_REQUEST_COMPLETED = "http.request.completed"
    HTTP_REQUEST_FAILED = "http.request.failed"
    WS_CONNECTED = "ws.connected"
    WS_DISCONNECTED = "ws.disconnected"
    CONFIG_VALIDATION_FAILED = "config.validation_failed"
    SECURITY_RATE_LIMIT_TRIGGERED = "security.rate_limit_triggered"
    TELEMETRY_CONFIGURATION_FAILED = "telemetry.configuration_failed"
    TELEMETRY_SHUTDOWN_FAILED = "telemetry.shutdown_failed"


# --- M1.18 logging-context plumbing (binding happens elsewhere) --------

_request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
_user_id_var: ContextVar[str | None] = ContextVar("user_id", default=None)
_job_id_var: ContextVar[str | None] = ContextVar("job_id", default=None)
_worker_id_var: ContextVar[str | None] = ContextVar("worker_id", default=None)

_CONTEXT_VARS: dict[str, ContextVar[str | None]] = {
    "request_id": _request_id_var,
    "user_id": _user_id_var,
    "job_id": _job_id_var,
    "worker_id": _worker_id_var,
}


@contextmanager
def bind_log_context(
    *,
    request_id: str | None = None,
    user_id: str | None = None,
    job_id: str | None = None,
    worker_id: str | None = None,
) -> Iterator[None]:
    """Bind correlation IDs (M1.18) for every log record emitted within."""

    values = {
        "request_id": request_id,
        "user_id": user_id,
        "job_id": job_id,
        "worker_id": worker_id,
    }
    tokens: dict[str, Token[str | None]] = {
        name: _CONTEXT_VARS[name].set(value) for name, value in values.items() if value is not None
    }
    try:
        yield
    finally:
        for name, token in tokens.items():
            _CONTEXT_VARS[name].reset(token)


def get_current_request_id() -> str | None:
    """The request ID bound by the innermost ``bind_log_context()``, if any.

    Used by API error handlers (M1.17) to stamp ``request_id`` into an
    error envelope without threading it through every call site.
    """

    return _request_id_var.get()


class _ContextInjectingFilter(logging.Filter):
    """Attaches the current request/user/job/worker IDs to every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        for name, var in _CONTEXT_VARS.items():
            if not hasattr(record, name):
                setattr(record, name, var.get())
        if not hasattr(record, "event"):
            record.event = None
        if not hasattr(record, "duration_ms"):
            record.duration_ms = None
        return True


# --- M1.6.4 secret redaction --------------------------------------------

_SECRET_FIELD_MARKERS = (
    "password",
    "sessionid",
    "sessiontoken",  # M1.8's actual field name (generate_session_token/
    # hash_session_token) — M1.6.4's own list says "session_id," an
    # older/different term for the same concept; both are covered.
    "csrf",
    "apikey",
    "brokertoken",
    "refreshtoken",
    "authorization",
)


def redact_secret(value: str | None) -> str:
    """Never reveal a secret's value, length, or presence/absence in logs."""

    return "<redacted>"


def _is_secret_like_key(key: str) -> bool:
    normalized = key.lower().replace("_", "")
    return any(marker in normalized for marker in _SECRET_FIELD_MARKERS)


def scrub_secret_like_fields(data: Mapping[str, Any]) -> dict[str, Any]:
    """Redact values under secret-looking keys (M1.6.4) in an arbitrary
    mapping. Shared by ``SecretRedactionFilter`` and, e.g., the M1.17
    error envelope's "secrets never appear in details" rule."""

    return {
        key: redact_secret(value) if isinstance(value, str) and _is_secret_like_key(key) else value
        for key, value in data.items()
    }


class SecretRedactionFilter(logging.Filter):
    """Redacts known secret-setting names (M1.6.4) out of ``extra`` fields.

    Never logged, per M1.6.4: password, password_hash, session_id, csrf
    token, API key, broker token, refresh token, full Authorization header.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        for key, value in vars(record).items():
            if key in _RESERVED_LOGRECORD_KEYS:
                continue
            if isinstance(value, str) and _is_secret_like_key(key):
                setattr(record, key, redact_secret(value))
        return True


_RESERVED_LOGRECORD_KEYS = frozenset(vars(logging.LogRecord("", 0, "", 0, "", (), None)))

# Fields JsonFormatter already places explicitly in the payload —
# excluded from the generic "any other extra field" loop below so they
# are never duplicated under two different dict keys.
_EXPLICITLY_HANDLED_LOG_FIELDS = frozenset(
    {"event", "request_id", "user_id", "job_id", "worker_id", "duration_ms"}
)


# --- M1.19.1 output formats ----------------------------------------------


class JsonFormatter(logging.Formatter):
    """Required JSON fields per M1.19.1. Structured values live in fields,
    never only inside the free-form ``message``."""

    def format(self, record: logging.LogRecord) -> str:
        import json

        timestamp = datetime.fromtimestamp(record.created, tz=UTC).isoformat(
            timespec="milliseconds"
        )
        payload: dict[str, Any] = {
            "timestamp": timestamp.replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "event": getattr(record, "event", None),
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
            "user_id": getattr(record, "user_id", None),
            "job_id": getattr(record, "job_id", None),
            "worker_id": getattr(record, "worker_id", None),
            "duration_ms": getattr(record, "duration_ms", None),
        }
        # Any other structured field a caller passed via
        # `log_event(..., **fields)`/`extra=` — dropping these here
        # would silently defeat M1.19.1's "never embed important
        # structured values only inside free-form message," since
        # log_event's whole point is putting them in fields, not text.
        for key, value in vars(record).items():
            if key in _RESERVED_LOGRECORD_KEYS or key in _EXPLICITLY_HANDLED_LOG_FIELDS:
                continue
            payload[key] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class HumanFormatter(logging.Formatter):
    """Readable console output for local development (M1.19.1 allows this)."""

    def __init__(self) -> None:
        super().__init__(fmt="%(asctime)s %(levelname)-8s %(name)s %(event)s %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        if not hasattr(record, "event"):
            record.event = "-"
        elif record.event is None:
            record.event = "-"
        return super().format(record)


def log_event(
    logger: logging.Logger,
    level: int,
    event: LogEvent | str,
    message: str,
    **fields: Any,
) -> None:
    """Emit a structured event without burying fields inside free text."""

    logger.log(level, message, extra={"event": str(event), **fields})


# --- configuration entrypoint --------------------------------------------

_active_handler: logging.Handler | None = None


def configure_logging(settings: Settings, *, force: bool = False) -> None:
    """Configure the root logger exactly once (M1.5.3 step 2).

    Only ever adds/removes the single handler this function itself
    installed — never touches handlers other code (e.g. pytest's
    ``caplog``) attaches to the root logger.
    """

    global _active_handler

    root = logging.getLogger()
    if _active_handler is not None:
        if not force:
            return
        root.removeHandler(_active_handler)

    handler = logging.StreamHandler()
    handler.setFormatter(HumanFormatter() if settings.app_env == "development" else JsonFormatter())
    handler.addFilter(_ContextInjectingFilter())
    handler.addFilter(SecretRedactionFilter())

    root.addHandler(handler)
    root.setLevel(settings.app_log_level)
    _active_handler = handler
