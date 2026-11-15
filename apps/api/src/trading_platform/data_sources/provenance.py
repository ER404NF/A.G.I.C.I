"""M0.30 Internal data API — provenance envelope.

Source: spec/milestones/M00.md M0.30. "Future UI/AI/strategy code should
call internal endpoints only" — the `GET /api/v1/...` routes themselves
belong to `apps/api/src/trading_platform/api/router.py`, a file M1.3
reserves for M01's FastAPI app (M00 deliberately has no FastAPI
dependency; adding HTTP routes now would cross that milestone boundary
before M01's own tasks build the app to host them). What M00 *can* and
does provide is the exact response shape every such route must use:
data wrapped with its provenance, never returned bare.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from trading_platform.data_sources.registry import ProviderRegistryEntry


class Provenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    trust_class: str
    coverage: str | None = None
    retrieved_at: datetime


class DataResponse[T](BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: list[T]
    provenance: Provenance


def wrap_with_provenance[T](
    data: list[T],
    *,
    provider_entry: ProviderRegistryEntry,
    retrieved_at: datetime,
    coverage: str | None = None,
) -> DataResponse[T]:
    return DataResponse[T](
        data=data,
        provenance=Provenance(
            provider=provider_entry.id,
            trust_class=provider_entry.trust_class,
            coverage=coverage,
            retrieved_at=retrieved_at,
        ),
    )
