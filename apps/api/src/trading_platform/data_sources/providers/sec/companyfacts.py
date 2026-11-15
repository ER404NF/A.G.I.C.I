"""M0.8.5 Company Facts, M0.8.6 XBRL frame example.

Source: `https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json`
(the preferred $0 source for structured financial concepts) and
`https://data.sec.gov/api/xbrl/frames/{taxonomy}/{concept}/{unit}/{period}.json`
(cross-company research only when calendrical alignment is appropriate).
"""

from __future__ import annotations

from pydantic import ValidationError

from trading_platform.data_sources.providers.sec.fair_access import DATA_BASE_URL, SecHttpClient
from trading_platform.data_sources.providers.sec.ticker_map import format_cik
from trading_platform.data_sources.raw_model import (
    STRICT_PROVIDER_CONFIG,
    ProviderSchemaDrift,
    RawProviderModel,
)


class CompanyFactEntry(RawProviderModel):
    """One reported value exactly as the SEC sends it (``units.<unit>[n]``).

    Every key of the entry is modelled, so an extra key is a loud ``ProviderSchemaDrift`` (M0.46:
    unknown field -> fail, do not guess) instead of data silently dropped by hand-picked keys.
    ``start`` is absent on instant (balance-sheet) facts; ``frame`` only on the one entry per
    period the SEC marks as the calendar-aligned one.
    """

    model_config = STRICT_PROVIDER_CONFIG

    start: str | None = None
    end: str
    val: int | float
    accn: str
    fy: int | None = None
    fp: str | None = None
    form: str
    filed: str
    frame: str | None = None


class CompanyFactConcept(RawProviderModel):
    model_config = STRICT_PROVIDER_CONFIG

    label: str | None = None
    description: str | None = None
    units: dict[str, list[CompanyFactEntry]]


class CompanyFactsDocument(RawProviderModel):
    """The whole ``companyfacts`` document: ``facts.<taxonomy>.<concept>``."""

    model_config = STRICT_PROVIDER_CONFIG

    cik: int
    entityName: str  # noqa: N815 - the SEC's own key
    facts: dict[str, dict[str, CompanyFactConcept]]


class CompanyFactDatapoint(RawProviderModel):
    value: float
    unit: str
    period_start: str | None = None
    period_end: str
    filed_at: str
    form: str
    accession_number: str
    fiscal_year: int | None = None
    fiscal_period: str | None = None
    frame: str | None = None


def parse_companyfacts(payload: dict) -> CompanyFactsDocument:
    """Validate a whole Company Facts document; unknown or mistyped fields raise."""

    try:
        return CompanyFactsDocument.model_validate(payload)
    except ValidationError as exc:
        raise ProviderSchemaDrift("sec_edgar", "companyfacts", exc) from None


def companyfacts_url(cik: int | str) -> str:
    return f"{DATA_BASE_URL}/api/xbrl/companyfacts/CIK{format_cik(cik)}.json"


def frame_url(*, taxonomy: str, concept: str, unit: str, period: str) -> str:
    """M0.8.6: e.g. us-gaap/AccountsPayableCurrent/USD/CY2025Q4I."""
    return f"{DATA_BASE_URL}/api/xbrl/frames/{taxonomy}/{concept}/{unit}/{period}.json"


def extract_concept_datapoints(
    payload: dict, *, taxonomy: str, concept: str
) -> list[CompanyFactDatapoint]:
    """Extract every reported datapoint for one concept, across all reported units."""
    document = parse_companyfacts(payload)
    concept_data = document.facts.get(taxonomy, {}).get(concept)
    if concept_data is None:
        raise KeyError(f"concept {concept!r} not present under taxonomy {taxonomy!r}")

    return [
        CompanyFactDatapoint(
            value=entry.val,
            unit=unit,
            period_start=entry.start,
            period_end=entry.end,
            filed_at=entry.filed,
            form=entry.form,
            accession_number=entry.accn,
            fiscal_year=entry.fy,
            fiscal_period=entry.fp,
            frame=entry.frame,
        )
        for unit, entries in concept_data.units.items()
        for entry in entries
    ]


def fetch_companyfacts(http_client: SecHttpClient, cik: int | str) -> dict:
    return http_client.get_json(companyfacts_url(cik))


def fetch_frame(
    http_client: SecHttpClient, *, taxonomy: str, concept: str, unit: str, period: str
) -> dict:
    return http_client.get_json(
        frame_url(taxonomy=taxonomy, concept=concept, unit=unit, period=period)
    )
