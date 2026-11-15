"""EIA API v2 response models (documentation read 2026-11-03).

Rows are dataset-specific, so they stay dictionaries; the envelope is typed. Unknown envelope keys
are tolerated (EIA adds keys such as the add-in version) but never read, and the 5000-row warning
EIA describes is detected from the row count and ``total`` rather than from a message whose place in
the document the documentation does not state.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from trading_platform.data_sources.raw_model import ProviderSchemaDrift


class EiaDataResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    total: str | int
    dateFormat: str  # noqa: N815 - EIA's own keys
    frequency: str
    data: list[dict[str, Any]]
    description: str | None = None

    @property
    def total_rows(self) -> int:
        return int(self.total)


class EiaDataEnvelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    response: EiaDataResponse


class EiaFrequency(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    description: str | None = None
    query: str | None = None
    format: str | None = None


class EiaDataColumn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    alias: str | None = None
    units: str | None = None


class EiaRouteMetadata(BaseModel):
    """What a route (without ``/data``) says about itself."""

    model_config = ConfigDict(extra="ignore")

    id: str | None = None
    name: str | None = None
    description: str | None = None
    frequency: list[EiaFrequency] = []
    facets: list[dict[str, Any]] = []
    data: dict[str, EiaDataColumn] = {}
    startPeriod: str | None = None  # noqa: N815
    endPeriod: str | None = None  # noqa: N815
    defaultDateFormat: str | None = None  # noqa: N815
    routes: list[dict[str, Any]] = []


def parse_data(body: dict[str, Any]) -> EiaDataResponse:
    try:
        return EiaDataEnvelope.model_validate(body).response
    except ValidationError as exc:
        raise ProviderSchemaDrift("eia", "data response", exc) from None


def parse_metadata(body: dict[str, Any]) -> EiaRouteMetadata:
    try:
        return EiaRouteMetadata.model_validate(body.get("response", body))
    except ValidationError as exc:
        raise ProviderSchemaDrift("eia", "route metadata", exc) from None
