"""M0.28 import manifest — exact fields from the spec's own example.

The manifest's own field is named `schema` (see M0.28's YAML example);
that shadows `pydantic.BaseModel`'s namespace, so it's modeled as
`schema_name` with `schema` as its wire alias.
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field, model_validator

from trading_platform.data_sources.contracts import AdjustmentMode

#: Only ohlcv_v1 is implemented this pass; a manifest declaring a different
#: schema is rejected rather than silently coerced into this shape.
SUPPORTED_SCHEMAS = ("ohlcv_v1",)


class ImportManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    provider: str
    source_name: str
    asset_class: str
    market: str
    schema_name: str = Field(alias="schema")
    symbol: str
    currency: str
    adjustment: AdjustmentMode
    timezone: str
    first_row_date: date
    last_row_date: date
    source_url: str | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def _check_manifest(self) -> ImportManifest:
        if self.schema_name not in SUPPORTED_SCHEMAS:
            raise ValueError(
                f"unsupported import schema {self.schema_name!r}; supported: {SUPPORTED_SCHEMAS}"
            )
        if self.last_row_date < self.first_row_date:
            raise ValueError("last_row_date must not precede first_row_date")
        if len(self.currency) != 3:
            raise ValueError("currency must be a 3-letter code")
        return self
