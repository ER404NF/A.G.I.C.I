"""M1.20 Observability / OpenTelemetry hook.

The one behavior M1.20 cares most about — "application must work
fully with telemetry disabled" — is verified by proving
`configure_telemetry` never touches the OpenTelemetry SDK's global
state when `OTEL_ENABLED` is false (the default), not merely by
asserting it "returns None."
"""

from opentelemetry.sdk.trace import TracerProvider

from trading_platform.observability import telemetry


def test_configure_telemetry_never_touches_otel_globals_when_disabled(
    settings_factory, monkeypatch
) -> None:
    def _fail_if_called(*args: object, **kwargs: object) -> None:
        raise AssertionError("set_tracer_provider must not be called while OTEL_ENABLED=false")

    monkeypatch.setattr(telemetry.trace, "set_tracer_provider", _fail_if_called)

    settings = settings_factory(app_env="test", otel_enabled=False)
    telemetry.configure_telemetry(settings)

    assert telemetry._tracer_provider is None

    telemetry.shutdown_telemetry()  # must not raise even though nothing was configured


def test_configure_telemetry_sets_up_a_real_tracer_provider_when_enabled(settings_factory) -> None:
    telemetry._tracer_provider = None  # isolate from any other test's state

    settings = settings_factory(app_env="test", otel_enabled=True)
    try:
        telemetry.configure_telemetry(settings)
        assert isinstance(telemetry._tracer_provider, TracerProvider)
    finally:
        telemetry.shutdown_telemetry()

    assert telemetry._tracer_provider is None


def test_configure_telemetry_is_idempotent(settings_factory) -> None:
    telemetry._tracer_provider = None

    settings = settings_factory(app_env="test", otel_enabled=True)
    try:
        telemetry.configure_telemetry(settings)
        first_provider = telemetry._tracer_provider
        telemetry.configure_telemetry(settings)  # second call must be a no-op
        assert telemetry._tracer_provider is first_provider
    finally:
        telemetry.shutdown_telemetry()


def test_configure_telemetry_never_raises_even_if_the_sdk_setup_fails(
    settings_factory, monkeypatch
) -> None:
    """M1.52: 'telemetry exporter down -> business app remains
    functional if telemetry optional.' A broken OpenTelemetry SDK call
    must be logged and swallowed here, never allowed to crash app
    startup."""
    telemetry._tracer_provider = None

    def _boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("simulated exporter/SDK failure")

    monkeypatch.setattr(telemetry, "TracerProvider", _boom)

    settings = settings_factory(app_env="test", otel_enabled=True)
    telemetry.configure_telemetry(settings)  # must not raise

    assert telemetry._tracer_provider is None


def test_shutdown_telemetry_never_raises_even_if_the_sdk_shutdown_fails(settings_factory) -> None:
    telemetry._tracer_provider = None

    settings = settings_factory(app_env="test", otel_enabled=True)
    telemetry.configure_telemetry(settings)
    assert telemetry._tracer_provider is not None

    def _boom() -> None:
        raise RuntimeError("simulated shutdown failure")

    telemetry._tracer_provider.shutdown = _boom  # type: ignore[method-assign]
    telemetry.shutdown_telemetry()  # must not raise

    assert telemetry._tracer_provider is None
