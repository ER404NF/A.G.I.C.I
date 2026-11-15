"""Parse an SDMX-JSON ("jsondata") response into flat FX observation rows.

SDMX-JSON encodes each requested series as a colon-separated key of
dimension-value indices (e.g. `"0:0:0:0:0"`), with the actual dimension
values listed separately under `structure.dimensions.series`, and
observation dates listed once under
`structure.dimensions.observation[*].values` (id `TIME_PERIOD`) rather
than repeated per observation. This keeps the parser correct for both a
single-currency query (M0.15.3) and a multi-currency one (M0.15.5),
without hard-coding a fixed dimension count.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass
class EcbFxRow:
    currency: str
    observation_date: date
    value: float


def parse_sdmx_json(payload: dict) -> list[EcbFxRow]:
    series_dims = payload["structure"]["dimensions"]["series"]
    observation_dims = payload["structure"]["dimensions"]["observation"]

    try:
        currency_dim_index = next(i for i, dim in enumerate(series_dims) if dim["id"] == "CURRENCY")
    except StopIteration:
        raise ValueError("SDMX-JSON response has no CURRENCY series dimension") from None
    currency_values = series_dims[currency_dim_index]["values"]

    try:
        time_period_dim = next(d for d in observation_dims if d["id"] == "TIME_PERIOD")
    except StopIteration:
        raise ValueError("SDMX-JSON response has no TIME_PERIOD observation dimension") from None
    time_period_values = [v["id"] for v in time_period_dim["values"]]

    rows: list[EcbFxRow] = []
    for series_key, series_data in payload["dataSets"][0]["series"].items():
        dimension_indices = [int(part) for part in series_key.split(":")]
        currency = currency_values[dimension_indices[currency_dim_index]]["id"]
        for obs_index_str, obs_value in series_data["observations"].items():
            observation_date = date.fromisoformat(time_period_values[int(obs_index_str)])
            rows.append(
                EcbFxRow(currency=currency, observation_date=observation_date, value=obs_value[0])
            )
    return rows
