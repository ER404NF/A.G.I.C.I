"""M0.4 machine-readable provider registry + M0.29 provider selection algorithm.

Source: spec/milestones/M00.md M0.4, M0.29. Both sections are "flat"
(no numbered subsections) and have **no task packets at all** in
`spec/tasks/M00/` — confirmed by a full section-by-section audit this
pass (see docs/PROGRESS.md); implemented anyway per AGENTS.md, since this
is the literal mechanism M0.0 exists to create:

    Feature code
        -> Canonical internal service
        -> Provider adapter selected from Source Registry
        -> External source
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict

from trading_platform.data_sources.metrics import DEFAULT_METRICS, DataMetrics


class UnknownProviderError(KeyError):
    """M0.4: 'Registry loader must reject an unknown provider ID.'"""


class NoUsableProviderError(Exception):
    """M0.29: raised when `select_provider` finds no eligible candidate."""


class ProviderRegistryEntry(BaseModel):
    """M0.4's minimum schema, field-for-field."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    asset_classes: list[str]
    data_types: list[str]
    cost_tier: str
    trust_class: str
    auth_type: str
    env_vars: list[str] = []
    base_urls: dict[str, str] = {}
    limits: dict[str, int | float] = {}
    freshness: dict[str, str | int | bool] = {}
    production_allowed_for_this_project: bool
    external_redistribution_allowed: bool
    enabled: bool = True
    zero_budget_compatible: bool = True
    notes: list[str] = []
    docs: list[str] = []


class ProviderRegistry:
    def __init__(self, entries: dict[str, ProviderRegistryEntry]) -> None:
        self._entries = entries

    @classmethod
    def from_entries(cls, entries: list[ProviderRegistryEntry]) -> ProviderRegistry:
        return cls({entry.id: entry for entry in entries})

    def __len__(self) -> int:
        return len(self._entries)

    def get(self, provider_id: str) -> ProviderRegistryEntry:
        try:
            return self._entries[provider_id]
        except KeyError:
            raise UnknownProviderError(provider_id) from None

    def find(self, *, asset_class: str, data_type: str) -> list[ProviderRegistryEntry]:
        return [
            e
            for e in self._entries.values()
            if asset_class in e.asset_classes and data_type in e.data_types
        ]

    def list_all(self) -> list[ProviderRegistryEntry]:
        """Every entry, enabled or not, in registry (file) order — for the
        public capability listing (M2.53), which must also show disabled
        sources truthfully as blocked."""
        return list(self._entries.values())

    def list_enabled(self) -> list[ProviderRegistryEntry]:
        """M1.33: enumerate every provider currently eligible for
        selection, independent of any particular asset class/data type
        request — e.g. for a readiness/diagnostics listing."""
        return [e for e in self._entries.values() if e.enabled]

    def by_asset_class(self, asset_class: str) -> list[ProviderRegistryEntry]:
        """M1.33: filter by asset class alone (unlike `find`, which
        also requires a data type) — e.g. "every provider that can
        serve `us_equity` data, in any form"."""
        return [e for e in self._entries.values() if asset_class in e.asset_classes]


@dataclass
class DataRequest:
    asset_class: str
    data_type: str
    timeframe: str | None = None


def select_provider(
    registry: ProviderRegistry,
    request: DataRequest,
    *,
    trust_rank: dict[str, int],
    health_status: dict[str, str] | None = None,
    metrics: DataMetrics | None = None,
) -> ProviderRegistryEntry:
    """M0.29's deterministic selector.

    `trust_rank` maps a `trust_class` string to a sort rank (lower =
    preferred) — the caller supplies it rather than this module inventing
    a fixed ordering, since the "right" trust ordering can be
    domain-specific. `health_status` maps provider id -> "UP"/"DEGRADED"/
    "DOWN"; a provider is never selected while "DOWN". When a DOWN provider was skipped and another
    one is chosen in its place, that is a fallback and is counted (``data_provider_fallback_total``,
    M0.47): a substitution is never silent.
    """
    health_status = health_status or {}
    candidates = registry.find(asset_class=request.asset_class, data_type=request.data_type)
    candidates = [c for c in candidates if c.enabled]
    candidates = [c for c in candidates if c.cost_tier == "free"]
    candidates.sort(key=lambda c: trust_rank.get(c.trust_class, 999))
    preferred = candidates[0] if candidates else None
    candidates = [c for c in candidates if health_status.get(c.id, "UP") != "DOWN"]

    if not candidates:
        raise NoUsableProviderError(request)

    chosen = candidates[0]
    if preferred is not None and preferred.id != chosen.id:
        (metrics if metrics is not None else DEFAULT_METRICS).fallback(preferred.id, chosen.id)
    return chosen
