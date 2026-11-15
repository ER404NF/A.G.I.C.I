"""Load the provider registry from `config/data_sources.yaml` (M0.4)."""

from __future__ import annotations

from pathlib import Path

import yaml

from trading_platform.data_sources.registry import ProviderRegistry, ProviderRegistryEntry


def load_registry_from_yaml(path: Path) -> ProviderRegistry:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    sources = raw.get("sources", []) if raw else []
    entries = [ProviderRegistryEntry.model_validate(entry) for entry in sources]
    return ProviderRegistry.from_entries(entries)
