"""Loader for ``config/instrument_master.yaml`` (M3).

Validated with pydantic so a typo'd threshold or a malformed exchange map fails loudly at
load time rather than silently changing reconciliation behaviour.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from trading_platform.instruments.anomaly import AnomalyThresholds


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AnomalyConfig(_Model):
    max_record_count_drop: float = Field(gt=0, le=1)
    max_unparsable_ratio: float = Field(gt=0, le=1)
    min_records: int = Field(ge=0)


class SnapshotStorageConfig(_Model):
    raw_subdir: str


class NasdaqTraderConfig(_Model):
    nasdaq_listed_mic: str = Field(pattern=r"^[A-Z0-9]{4}$")
    market_categories: dict[str, str]
    other_listed_exchange_to_mic: dict[str, str]

    @field_validator("other_listed_exchange_to_mic")
    @classmethod
    def _mics(cls, value: dict[str, str]) -> dict[str, str]:
        for code, mic in value.items():
            if len(code) != 1 or len(mic) != 4 or not mic.isalnum() or mic != mic.upper():
                raise ValueError(f"invalid exchange mapping {code!r} -> {mic!r}")
        return value


class SourceConfig(_Model):
    parser_id: str
    default_url: str
    asset_scope: str
    auth: str
    cost: str
    refresh_cadence: str
    rights_note: str
    last_verified: str
    # a HEALTHY source with no success within this window is reported STALE (M3.15)
    stale_after_hours: int = Field(default=72, ge=1)
    # M3.2.14 / M3 test 027: a source whose terms limit where it may run (Nasdaq Fund Network data:
    # internal, non-commercial use) is refused, with no request made, in any other deployment mode.
    # Absent means every mode. Values are the project's `DeploymentMode` names.
    allowed_deployment_modes: list[str] | None = None

    @field_validator("allowed_deployment_modes")
    @classmethod
    def _known_modes(cls, value: list[str] | None) -> list[str] | None:
        if value is not None:
            unknown = set(value) - {"LOCAL_PERSONAL", "PUBLIC"}
            if not value or unknown:
                raise ValueError(f"allowed_deployment_modes must name known modes, got {value!r}")
        return value

    def allowed_in(self, deployment_mode: str) -> bool:
        return (
            self.allowed_deployment_modes is None
            or deployment_mode in self.allowed_deployment_modes
        )

    @field_validator("default_url")
    @classmethod
    def _https(cls, value: str) -> str:
        if urlparse(value).scheme != "https":
            raise ValueError("source URLs must be https")
        return value

    @property
    def host(self) -> str:
        return (urlparse(self.default_url).hostname or "").lower()


class ManualSourceConfig(_Model):
    parser_id: str
    official_url: str
    asset_scope: str
    auth: str
    cost: str
    refresh_cadence: str
    import_commands: list[str]
    rights_note: str
    last_verified: str

    @field_validator("official_url")
    @classmethod
    def _https(cls, value: str) -> str:
        if urlparse(value).scheme != "https":
            raise ValueError("source URLs must be https")
        return value


class InstrumentMasterConfig(_Model):
    anomaly_gates: AnomalyConfig
    snapshot_storage: SnapshotStorageConfig
    nasdaq_trader: NasdaqTraderConfig
    sources: dict[str, SourceConfig]
    manual_sources: dict[str, ManualSourceConfig] = {}

    def thresholds(self) -> AnomalyThresholds:
        gates = self.anomaly_gates
        return AnomalyThresholds(
            max_record_count_drop=gates.max_record_count_drop,
            max_unparsable_ratio=gates.max_unparsable_ratio,
            min_records=gates.min_records,
        )

    def allowed_hosts(self) -> set[str]:
        return {source.host for source in self.sources.values()}


def load_instrument_master_config(path: Path) -> InstrumentMasterConfig:
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"cannot read {path}: {type(exc).__name__}") from exc
    return InstrumentMasterConfig.model_validate(document)
