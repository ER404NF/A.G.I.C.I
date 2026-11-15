"""M0.47 provider metrics: the ten required names, a tiny registry, Prometheus text.

Source: spec/milestones/M00.md M0.47 ("Expose at minimum"). The ten metric names and their label
sets are fixed here; nothing else can be recorded, so a label can never carry a URL, a query string
or a credential (a FRED request carries its key in the query), and the number of series stays
bounded by the provider registry. No third-party metrics package: a counter and a gauge are a
dict and a lock, and the text form is the Prometheus exposition format any scraper reads.

Scope: one process. The API, the worker and the news collector each have their own registry; what a
scrape of the API shows is what the API process did. ADR-0066 records that decision.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum


class MetricKind(StrEnum):
    COUNTER = "counter"
    GAUGE = "gauge"


@dataclass(frozen=True)
class MetricSpec:
    name: str
    kind: MetricKind
    labels: tuple[str, ...]
    help: str


METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        "data_provider_requests_total",
        MetricKind.COUNTER,
        ("provider", "status"),
        "Requests made to a provider, by HTTP status (or transport_error).",
    ),
    MetricSpec(
        "data_provider_latency_ms",
        MetricKind.GAUGE,
        ("provider",),
        "Latency of the most recent request to a provider, in milliseconds.",
    ),
    MetricSpec(
        "data_provider_rate_limit_remaining",
        MetricKind.GAUGE,
        ("provider",),
        "Tokens left in the provider's rate limiter after the most recent request.",
    ),
    MetricSpec(
        "data_provider_errors_total",
        MetricKind.COUNTER,
        ("provider", "error_type"),
        "Failed requests to a provider, by error type.",
    ),
    MetricSpec(
        "data_provider_last_success_timestamp",
        MetricKind.GAUGE,
        ("provider",),
        "Unix time of the most recent successful request to a provider.",
    ),
    MetricSpec(
        "data_provider_freshness_seconds",
        MetricKind.GAUGE,
        ("provider", "data_type"),
        "Age of the newest data a provider has delivered, in seconds.",
    ),
    MetricSpec(
        "data_provider_fallback_total",
        MetricKind.COUNTER,
        ("from", "to"),
        "Times one provider was replaced by another (an explicit, labelled fallback).",
    ),
    MetricSpec(
        "data_ingest_records_total",
        MetricKind.COUNTER,
        ("provider", "data_type"),
        "Records accepted into storage.",
    ),
    MetricSpec(
        "data_validation_failures_total",
        MetricKind.COUNTER,
        ("provider", "rule"),
        "Records refused by a validation rule.",
    ),
    MetricSpec(
        "data_duplicate_records_total",
        MetricKind.COUNTER,
        ("provider", "data_type"),
        "Records recognised as duplicates of data already held.",
    ),
)
SPECS: Mapping[str, MetricSpec] = {spec.name: spec for spec in METRICS}

#: The only error types a request can be filed under (a closed vocabulary keeps the series bounded).
ERROR_TYPES = frozenset(
    {
        "timeout",
        "connect",
        "network",
        "rate_limited",
        "auth",
        "client_error",
        "server_error",
        "invalid_response",
    }
)


class UnknownMetric(ValueError):
    """A name or label set that M0.47 does not list."""


def error_type_for_status(status: int) -> str:
    if status == 429:
        return "rate_limited"
    if status in (401, 403):
        return "auth"
    if 400 <= status < 500:
        return "client_error"
    return "server_error"


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class DataMetrics:
    """Counters and gauges for the ten M0.47 metrics. Thread-safe; the clock is injectable."""

    def __init__(self, *, wall_clock: Callable[[], float] = time.time) -> None:
        self._lock = threading.Lock()
        self._values: dict[tuple[str, tuple[str, ...]], float] = {}
        self._wall_clock = wall_clock

    # -- recording -------------------------------------------------------------------------------
    def _key(self, name: str, labels: Mapping[str, str]) -> tuple[str, tuple[str, ...]]:
        spec = SPECS.get(name)
        if spec is None:
            raise UnknownMetric(f"{name} is not an M0.47 metric")
        if set(labels) != set(spec.labels):
            raise UnknownMetric(f"{name} takes labels {spec.labels}, got {tuple(labels)}")
        return name, tuple(str(labels[label]) for label in spec.labels)

    def inc(self, name: str, amount: float = 1.0, **labels: str) -> None:
        self._add(name, amount, labels)

    def _add(self, name: str, amount: float, labels: Mapping[str, str]) -> None:
        if SPECS.get(name) is not None and SPECS[name].kind is not MetricKind.COUNTER:
            raise UnknownMetric(f"{name} is a gauge")
        if amount < 0:
            raise ValueError("a counter only goes up")
        key = self._key(name, labels)
        with self._lock:
            self._values[key] = self._values.get(key, 0.0) + amount

    def set(self, name: str, value: float, **labels: str) -> None:
        if SPECS.get(name) is not None and SPECS[name].kind is not MetricKind.GAUGE:
            raise UnknownMetric(f"{name} is a counter")
        key = self._key(name, labels)
        with self._lock:
            self._values[key] = float(value)

    # -- the events the provider layer records ---------------------------------------------------
    def request(self, provider: str, status: int | str, latency_ms: float) -> None:
        self.inc("data_provider_requests_total", provider=provider, status=str(status))
        self.set("data_provider_latency_ms", latency_ms, provider=provider)

    def success(self, provider: str) -> None:
        self.set("data_provider_last_success_timestamp", self._wall_clock(), provider=provider)

    def error(self, provider: str, error_type: str) -> None:
        if error_type not in ERROR_TYPES:
            raise UnknownMetric(f"{error_type!r} is not a known error type")
        self.inc("data_provider_errors_total", provider=provider, error_type=error_type)

    def rate_limit_remaining(self, provider: str, remaining: float) -> None:
        self.set("data_provider_rate_limit_remaining", remaining, provider=provider)

    def freshness(self, provider: str, data_type: str, seconds: float) -> None:
        self.set("data_provider_freshness_seconds", seconds, provider=provider, data_type=data_type)

    def fallback(self, source: str, target: str) -> None:
        self._add("data_provider_fallback_total", 1.0, {"from": source, "to": target})

    def ingested(self, provider: str, data_type: str, count: int = 1) -> None:
        self.inc("data_ingest_records_total", float(count), provider=provider, data_type=data_type)

    def validation_failure(self, provider: str, rule: str, count: int = 1) -> None:
        self.inc("data_validation_failures_total", float(count), provider=provider, rule=rule)

    def duplicate(self, provider: str, data_type: str, count: int = 1) -> None:
        self.inc(
            "data_duplicate_records_total", float(count), provider=provider, data_type=data_type
        )

    # -- reading ---------------------------------------------------------------------------------
    def get(self, name: str, **labels: str) -> float | None:
        key = self._key(name, labels)
        with self._lock:
            return self._values.get(key)

    def snapshot(self) -> dict[str, list[dict[str, object]]]:
        with self._lock:
            items = sorted(self._values.items())
        out: dict[str, list[dict[str, object]]] = {}
        for (name, label_values), value in items:
            spec = SPECS[name]
            out.setdefault(name, []).append(
                {"labels": dict(zip(spec.labels, label_values, strict=True)), "value": value}
            )
        return out

    def reset(self) -> None:
        with self._lock:
            self._values.clear()

    def render_prometheus(self) -> str:
        """The Prometheus text exposition format: HELP and TYPE for each metric, then its series."""

        with self._lock:
            items = sorted(self._values.items())
        by_name: dict[str, list[tuple[tuple[str, ...], float]]] = {}
        for (name, label_values), value in items:
            by_name.setdefault(name, []).append((label_values, value))
        lines: list[str] = []
        for spec in METRICS:
            lines.append(f"# HELP {spec.name} {spec.help}")
            lines.append(f"# TYPE {spec.name} {spec.kind.value}")
            for label_values, value in by_name.get(spec.name, []):
                rendered = ",".join(
                    f'{label}="{_escape(label_value)}"'
                    for label, label_value in zip(spec.labels, label_values, strict=True)
                )
                number = repr(int(value)) if float(value).is_integer() else repr(value)
                lines.append(f"{spec.name}{{{rendered}}} {number}")
        return "\n".join(lines) + "\n"


#: The process-wide registry the provider layer records into unless a test passes its own.
DEFAULT_METRICS = DataMetrics()
