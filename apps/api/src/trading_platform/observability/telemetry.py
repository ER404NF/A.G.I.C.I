"""M1.20 Observability / OpenTelemetry hook.

Source: spec/milestones/M01.md M1.20. Gated behind `OTEL_ENABLED`
(``Settings.observability.otel_enabled``, default ``False``) so the
application works fully with telemetry disabled — no paid
collector/backend is required, and enabling it must never change
business behavior, only observe it. Wired into `main.py`'s app
lifespan (startup calls `configure_telemetry`, shutdown calls
`shutdown_telemetry`); no request/DB/job code creates a span yet.

Per M1.52's failure-mode table ("telemetry exporter down -> telemetry
wrapper -> business app remains functional if telemetry optional"),
both functions catch and log rather than raise — a broken exporter or
SDK failure must never crash app startup/shutdown.
"""

from __future__ import annotations

import logging

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

from trading_platform.core.config import Settings
from trading_platform.core.logging import LogEvent, log_event

logger = logging.getLogger(__name__)

_tracer_provider: TracerProvider | None = None


def configure_telemetry(settings: Settings) -> None:
    """No-op unless telemetry is enabled. Idempotent — a second call
    while already configured does nothing (avoids the OpenTelemetry
    SDK's own "TracerProvider already set" warning). Never raises: a
    failure while setting up telemetry is logged and swallowed, not
    propagated into app startup (M1.52).

    Uses `ConsoleSpanExporter` — a free, local, zero-collector exporter
    (M1.20: "do not require a paid collector/backend"). Swap for a
    real OTLP exporter once one is actually deployed; that is a
    later-milestone concern, not M1's.
    """
    global _tracer_provider
    if not settings.observability.otel_enabled:
        return
    if _tracer_provider is not None:
        return

    try:
        resource = Resource.create({"service.name": settings.app_name})
        provider = TracerProvider(resource=resource)
        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
        trace.set_tracer_provider(provider)
        _tracer_provider = provider
    except Exception as exc:
        log_event(
            logger,
            logging.WARNING,
            LogEvent.TELEMETRY_CONFIGURATION_FAILED,
            "telemetry configuration failed; continuing without it",
            error=str(exc),
        )


def shutdown_telemetry() -> None:
    """Safe to call even when telemetry was never configured (disabled,
    or `configure_telemetry` never ran, or it failed) — M1.40's later
    graceful-shutdown sequence will call this unconditionally. Never
    raises, matching `configure_telemetry`'s own M1.52 guarantee."""
    global _tracer_provider
    if _tracer_provider is None:
        return
    try:
        _tracer_provider.shutdown()
    except Exception as exc:
        log_event(
            logger,
            logging.WARNING,
            LogEvent.TELEMETRY_SHUTDOWN_FAILED,
            "telemetry shutdown failed; ignoring",
            error=str(exc),
        )
    finally:
        _tracer_provider = None
