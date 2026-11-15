"""Raw BEA API response models (BEA API user guide, April 20, 2026 edition).

Every model forbids unknown fields (M0.46) and the NIPA data element uses strict types, so a
changed payload raises ``ProviderSchemaDrift`` instead of being read by guessing.
"""

from __future__ import annotations

from typing import Any

from pydantic import AliasChoices, Field, ValidationError

from trading_platform.data_sources.raw_model import (
    STRICT_PROVIDER_CONFIG,
    ProviderSchemaDrift,
    RawProviderModel,
)


class BeaRequestParam(RawProviderModel):
    ParameterName: str  # noqa: N815 - BEA's own keys
    ParameterValue: str


class BeaRequestEcho(RawProviderModel):
    RequestParam: list[BeaRequestParam]  # noqa: N815


class BeaError(RawProviderModel):
    APIErrorCode: str  # noqa: N815
    APIErrorDescription: str  # noqa: N815


class BeaDataset(RawProviderModel):
    DatasetName: str  # noqa: N815
    DatasetDescription: str  # noqa: N815


class BeaNote(RawProviderModel):
    NoteRef: str  # noqa: N815
    NoteText: str  # noqa: N815


class BeaDimension(RawProviderModel):
    Name: str  # noqa: N815
    DataType: str  # noqa: N815
    IsValue: str  # noqa: N815


class BeaNipaRow(RawProviderModel):
    """One NIPA data element, as the guide's NIPA appendix lists it."""

    model_config = STRICT_PROVIDER_CONFIG

    TableName: str  # noqa: N815
    SeriesCode: str  # noqa: N815
    LineNumber: str  # noqa: N815
    LineDescription: str  # noqa: N815
    TimePeriod: str  # noqa: N815
    metric_name: str = Field(validation_alias=AliasChoices("METRIC_NAME", "Metric_Name"))
    CL_UNIT: str  # noqa: N815
    UNIT_MULT: str  # noqa: N815
    DataValue: str  # noqa: N815 - "formatted with commas" per the guide
    NoteRef: str | None = None  # noqa: N815


class BeaNipaResults(RawProviderModel):
    """``Results`` of ``GetData`` on the NIPA dataset."""

    model_config = STRICT_PROVIDER_CONFIG

    Statistic: str | None = None  # noqa: N815
    UTCProductionTime: str | None = None  # noqa: N815
    NoteRef: str | None = None  # noqa: N815
    Dimensions: list[BeaDimension] = []  # noqa: N815
    Data: list[BeaNipaRow]  # noqa: N815
    Notes: list[BeaNote] = []  # noqa: N815


def split_results(body: dict[str, Any]) -> tuple[BeaError | None, dict[str, Any]]:
    """The error, if the API sent one, else the ``Results`` object (not yet interpreted)."""

    try:
        root = body["BEAAPI"]
        results = root["Results"]
        BeaRequestEcho.model_validate(root["Request"])
    except (KeyError, TypeError, ValidationError) as exc:
        raise ValueError("a BEA response must have BEAAPI.Request and BEAAPI.Results") from exc
    if not isinstance(results, dict):
        raise ValueError("BEAAPI.Results is not an object")
    if "Error" in results:
        try:
            return BeaError.model_validate(results["Error"]), results
        except ValidationError as exc:
            raise ProviderSchemaDrift("bea", "Results.Error", exc) from None
    return None, results
