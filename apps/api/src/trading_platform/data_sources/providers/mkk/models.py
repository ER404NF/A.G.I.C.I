"""Models of the MKK "KAP VYK API" (OpenAPI 3.0.3, version 0.0.1-apinizer-337-07a3583).

The specification is published without login on the MKK API portal
(https://apiportal.mkk.com.tr/products/6765bc408e6d51715bccf5a5/detail links to
https://apigwdev.mkk.com.tr/api/vyk?openapi) and was downloaded on 2026-11-03; a copy is the fixture
``tests/fixtures/data/mkk/vyk_openapi_0.0.1.json`` and a test compares the client with it.

Every schema in that document marks no property required, so every field here may be absent; what is
strict is that nothing OUTSIDE the document's property lists may appear (M0.46) and that each field
has the documented type. The Turkish field names (``borsaKodu``, ``sirketUnvan`` ...) are the
vendor's own and are kept as they are.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from trading_platform.data_sources.raw_model import (
    STRICT_PROVIDER_CONFIG,
    ProviderSchemaDrift,
    RawProviderModel,
)


class _Strict(RawProviderModel):
    model_config = STRICT_PROVIDER_CONFIG


class VykError(_Strict):
    """``VykErrorResponse``: what a 400 or a 500 carries."""

    code: str | None = None
    message: str | None = None


class MemberInfo(_Strict):
    id: str | None = None
    title: str | None = None
    stockCode: str | None = None  # noqa: N815 - the vendor's own keys throughout
    memberType: str | None = None  # noqa: N815
    kfifUrl: str | None = None  # noqa: N815


class CompanyInfo(_Strict):
    id: str | None = None
    memberType: str | None = None  # noqa: N815
    sermayeSistemi: str | None = None  # noqa: N815
    kayitliSermayeTavani: int | float | None = None  # noqa: N815
    kstSonGecerlilikTarihi: str | None = None  # noqa: N815
    sirketUnvan: str | None = None  # noqa: N815
    mksMbrId: str | None = None  # noqa: N815


class MemberSecurity(_Strict):
    isin: str | None = None
    isinDesc: str | None = None  # noqa: N815
    borsaKodu: str | None = None  # noqa: N815
    takasKodu: str | None = None  # noqa: N815
    tertipGroup: str | None = None  # noqa: N815
    capital: int | float | None = None
    currentCapital: int | float | None = None  # noqa: N815
    groupCode: str | None = None  # noqa: N815
    groupCodeDesc: str | None = None  # noqa: N815
    borsadaIslemeAcik: bool | None = None  # noqa: N815


class MemberSecuritiesResponse(_Strict):
    member: CompanyInfo | None = None
    securities: list[MemberSecurity] | None = None


class DetailResponse(_Strict):
    """``CompanyDetailResponse`` and ``FundDetailResponse`` share this shape (the fund one adds
    ``codeKey``)."""

    nameTr: str | None = None  # noqa: N815
    nameEn: str | None = None  # noqa: N815
    key: str | None = None
    publishDateTime: str | None = None  # noqa: N815
    value: dict[str, Any] | None = None
    codeKey: str | None = None  # noqa: N815


class LastDisclosureIndex(_Strict):
    lastDisclosureIndex: str | None = None  # noqa: N815


class FundInfo(_Strict):
    umbMemberOid: str | None = None  # noqa: N815
    fundOid: str | None = None  # noqa: N815
    fundId: int | float | None = None  # noqa: N815
    fundName: str | None = None  # noqa: N815
    fundCode: str | None = None  # noqa: N815
    fundType: str | None = None  # noqa: N815
    fundClass: str | None = None  # noqa: N815
    fundExpiry: str | None = None  # noqa: N815
    fundState: str | None = None  # noqa: N815
    fundMemberOid: str | None = None  # noqa: N815
    umbMemberTypes: str | None = None  # noqa: N815
    fundMemberTypes: str | None = None  # noqa: N815
    kapUrl: str | None = None  # noqa: N815
    nonInactiveCount: int | float | None = None  # noqa: N815
    fundCompanyId: str | None = None  # noqa: N815
    fundCompanyTitle: str | None = None  # noqa: N815


class DisclosureInfo(_Strict):
    """One row of the ``disclosures`` list (``DisclosureInfoResponse``)."""

    disclosureIndex: str | None = None  # noqa: N815
    disclosureType: str | None = None  # noqa: N815
    disclosureClass: str | None = None  # noqa: N815
    subReportIds: list[str] | None = None  # noqa: N815
    title: str | None = None
    companyId: str | None = None  # noqa: N815
    fundId: str | None = None  # noqa: N815
    fundCode: str | None = None  # noqa: N815
    acceptedDataFileTypes: list[str] | None = None  # noqa: N815


class Bilingual(_Strict):
    """``Subject``, ``Period`` and ``Summary``: the same text in Turkish and English."""

    tr: str | None = None
    en: str | None = None


class AttachmentUrl(_Strict):
    url: str | None = None
    fileName: str | None = None  # noqa: N815


class RelatedStock(_Strict):
    code: str | None = None


class HtmlMessage(_Strict):
    id: str | None = None
    tr: str | None = None
    en: str | None = None


class FlatData(_Strict):
    id: str | None = None
    content: dict[str, Any] | None = None


class DisclosureDetail(_Strict):
    """``DisclosureByIdResponse``: one disclosure with its sender, subject, time and attachments."""

    blockedStatus: str | None = None  # noqa: N815
    disclosureIndex: str | None = None  # noqa: N815
    senderId: str | None = None  # noqa: N815
    senderTitle: str | None = None  # noqa: N815
    senderExchCodes: list[str] | None = None  # noqa: N815
    behalfSenderId: str | None = None  # noqa: N815
    behalfSenderTitle: str | None = None  # noqa: N815
    behalfSenderExchCodes: list[str] | None = None  # noqa: N815
    behalfFundId: str | None = None  # noqa: N815
    behalfFundCode: str | None = None  # noqa: N815
    behalfFundTitle: str | None = None  # noqa: N815
    disclosureReason: str | None = None  # noqa: N815
    disclosureDelayStatus: str | None = None  # noqa: N815
    relatedDisclosureIndex: str | None = None  # noqa: N815
    disclosureType: str | None = None  # noqa: N815
    disclosureClass: str | None = None  # noqa: N815
    subject: Bilingual | None = None
    consolidation: str | None = None
    year: str | None = None
    period: Bilingual | None = None
    relatedStocks: list[RelatedStock] | None = None  # noqa: N815
    summary: Bilingual | None = None
    time: str | None = None
    link: str | None = None
    attachmentUrls: list[AttachmentUrl] | None = None  # noqa: N815
    eventType: str | None = None  # noqa: N815
    eventId: str | None = None  # noqa: N815
    htmlMessages: list[HtmlMessage] | None = None  # noqa: N815
    flatData: list[FlatData] | None = None  # noqa: N815
    presentation: list[FlatData] | None = None
    isBlocked: str | None = None  # noqa: N815
    isBlockedDescriptionTr: str | None = None  # noqa: N815
    isBlockedDescriptionEn: str | None = None  # noqa: N815


class CaProcessStatus(_Strict):
    refId: int | float | None = None  # noqa: N815
    status: str | None = None
    statusReason: str | None = None  # noqa: N815
    completeDate: str | None = None  # noqa: N815


def parse_items[T: RawProviderModel](model: type[T], body: Any, document: str) -> list[T]:
    """A list endpoint's body as models.

    The specification types each list endpoint's 200 body as ONE item while its description says the
    service returns the list, so both a JSON array and a single object are accepted (each element is
    validated strictly); the first real response settles which it is.
    """

    items = body if isinstance(body, list) else [body]
    try:
        return [model.model_validate(item) for item in items]
    except ValidationError as exc:
        raise ProviderSchemaDrift("mkk", document, exc) from None


def parse_one[T: RawProviderModel](model: type[T], body: Any, document: str) -> T:
    try:
        return model.model_validate(body)
    except ValidationError as exc:
        raise ProviderSchemaDrift("mkk", document, exc) from None
