"""One MKK ``disclosureDetail`` to a KAP disclosure (M8.43-M8.53).

The published contract types every field as a plain string and states no format and almost no code
list. What the contract DOES give: ``FR`` as a disclosure type and ``ODA`` as a disclosure class.
Everything else read from free text here is a PROJECT ASSUMPTION, checked only against synthetic
fixtures until a real response is seen (OWNER-ACTIONS 2f):

* ``time``: ISO 8601 with an offset, or ``dd.mm.yyyy HH:MM[:SS]`` in Istanbul time. Anything else
  fails loudly: a publication time is never guessed and never replaced by the crawl time.
* ``consolidation``, ``period``: a few Turkish and English labels; an unknown label becomes UNKNOWN
  and the source text is kept beside it.
* event types: words in the subject (M8.51 names the categories); no match is OTHER_DISCLOSURE.

Currency and presentation scale sit inside ``flatData``/``presentation``, whose content the contract
does not describe, so no financial fact is read from them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from trading_platform.data_sources.providers.mkk.models import DisclosureDetail
from trading_platform.fundamentals.normalization.periods import PeriodSemantics

KAP_PARSER_VERSION = "kap-vyk-1"
ISTANBUL = ZoneInfo("Europe/Istanbul")
PAGE_URL = "https://www.kap.org.tr/tr/Bildirim/{index}"  # M8.43
_INDEX = re.compile(r"^\d{1,15}$")
_LOCAL_TIME = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4}) (\d{2}):(\d{2})(?::(\d{2}))?$")


class KapContractError(ValueError):
    """The response no longer has the shape this parser was written against (M8.104 test 83)."""


@dataclass(frozen=True)
class KapAttachment:
    attachment_id: str | None  # None when the URL is not the API's own download path
    filename: str
    source_url: str


@dataclass(frozen=True)
class KapDisclosure:
    disclosure_id: str
    source_url: str
    published_at: datetime
    member_id: str
    company_name: str
    stock_codes: tuple[str, ...]
    disclosure_type: str | None
    disclosure_class: str | None
    event_type: str
    subject: dict[str, str]  # language -> original text, never translated
    summary: dict[str, str]
    messages: dict[str, str]  # the HTML body per language
    languages: tuple[str, ...]
    consolidation_scope: str  # CONSOLIDATED | UNCONSOLIDATED | UNKNOWN
    consolidation_label: str | None
    year: int | None
    period_label: str | None
    period_semantics: str | None
    related_disclosure_id: str | None
    attachments: tuple[KapAttachment, ...]
    is_financial_report: bool


def _fold(text: str) -> str:
    """Lower case that treats the Turkish dotted and dotless I as I expect them."""

    return text.replace("İ", "i").replace("I", "ı").lower().replace("ı", "i")


_CONSOLIDATION = {
    "konsolide": "CONSOLIDATED",
    "consolidated": "CONSOLIDATED",
    "konsolide olmayan": "UNCONSOLIDATED",
    "konsolide değil": "UNCONSOLIDATED",
    "unconsolidated": "UNCONSOLIDATED",
    "non-consolidated": "UNCONSOLIDATED",
}
_PERIODS = {
    "3 aylik": PeriodSemantics.QUARTER_ONLY,
    "3 months": PeriodSemantics.QUARTER_ONLY,
    "6 aylik": PeriodSemantics.YTD_2Q,
    "6 months": PeriodSemantics.YTD_2Q,
    "9 aylik": PeriodSemantics.YTD_3Q,
    "9 months": PeriodSemantics.YTD_3Q,
    "yillik": PeriodSemantics.ANNUAL,
    "annual": PeriodSemantics.ANNUAL,
}
# first match wins, most specific first
_EVENTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("TAKEOVER", ("pay alim teklifi", "tender offer", "takeover")),
    ("MERGER", ("birleşme", "merger")),
    ("ACQUISITION", ("devralma", "pay alimi", "acquisition")),
    ("RIGHTS_EVENT", ("rüçhan", "rights issue", "pre-emptive")),
    ("CAPITAL_DECREASE", ("sermaye azaltimi", "capital decrease", "capital reduction")),
    ("CAPITAL_INCREASE", ("sermaye artirimi", "capital increase")),
    ("DIVIDEND", ("kar payi", "temettü", "dividend")),
    ("GENERAL_MEETING", ("genel kurul", "general assembly", "general meeting")),
    ("CIRCUIT_BREAKER", ("devre kesici", "circuit breaker")),
)


def published_time(value: str | None) -> datetime:
    text = (value or "").strip()
    local = _LOCAL_TIME.match(text)
    if local:
        day, month, year, hour, minute, second = (int(g or 0) for g in local.groups())
        try:
            return datetime(year, month, day, hour, minute, second, tzinfo=ISTANBUL)
        except ValueError as exc:
            raise KapContractError(f"time is not a real moment: {text!r}") from exc
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise KapContractError(f"time has an unknown format: {text!r}") from exc
    if moment.tzinfo is None:
        raise KapContractError(f"time has no offset: {text!r}")
    return moment


def event_type(disclosure_type: str | None, disclosure_class: str | None, subject: str) -> str:
    if (disclosure_type or "").upper() == "FR":
        return "FINANCIAL_REPORT"
    folded = _fold(subject)
    for name, words in _EVENTS:
        if any(_fold(word) in folded for word in words):
            return name
    if (disclosure_class or "").upper() == "ODA":
        return "MATERIAL_EVENT"
    return "OTHER_DISCLOSURE"


def _languages(pair: object) -> dict[str, str]:
    if pair is None:
        return {}
    return {
        language: text.strip()
        for language in ("tr", "en")
        if (text := getattr(pair, language, None)) and text.strip()
    }


def _attachment_id(url: str) -> str | None:
    """Only the API's own download path gives an id; no other address is ever fetched."""

    match = re.search(r"/downloadAttachment/([A-Za-z0-9_-][A-Za-z0-9_.-]{0,63})$", url)
    return match.group(1) if match else None


def parse_disclosure(detail: DisclosureDetail) -> KapDisclosure:
    index = (detail.disclosureIndex or "").strip()
    if not _INDEX.match(index):
        raise KapContractError("the disclosure has no numeric disclosureIndex")
    member = (detail.senderId or "").strip()
    name = (detail.senderTitle or "").strip()
    if not member or not name:
        raise KapContractError("the disclosure names no sender")
    subject = _languages(detail.subject)
    summary = _languages(detail.summary)
    messages: dict[str, str] = {}
    for message in detail.htmlMessages or []:
        for language, text in _languages(message).items():
            messages[language] = messages.get(language, "") + text
    languages = tuple(
        language for language in ("tr", "en") if language in (subject | summary | messages)
    )
    label = (detail.consolidation or "").strip() or None
    period = _languages(detail.period)
    period_label = period.get("tr") or period.get("en")
    semantics = next(
        (found for text in period.values() if (found := _PERIODS.get(_fold(text)))), None
    )
    year = (detail.year or "").strip()
    related = (detail.relatedDisclosureIndex or "").strip()
    disclosure_type = detail.disclosureType
    attachments = tuple(
        KapAttachment(
            attachment_id=_attachment_id(item.url or ""),
            filename=(item.fileName or "attachment").strip()[:200],
            source_url=(item.url or "").strip(),
        )
        for item in detail.attachmentUrls or []
        if (item.url or "").strip()
    )
    return KapDisclosure(
        disclosure_id=index,
        source_url=PAGE_URL.format(index=index),
        published_at=published_time(detail.time),
        member_id=member,
        company_name=name,
        stock_codes=tuple(
            dict.fromkeys(
                code.strip().upper()
                for code in [
                    *(stock.code or "" for stock in detail.relatedStocks or []),
                    *(detail.senderExchCodes or []),
                ]
                if code.strip()
            )
        ),
        disclosure_type=disclosure_type,
        disclosure_class=detail.disclosureClass,
        event_type=event_type(disclosure_type, detail.disclosureClass, " ".join(subject.values())),
        subject=subject,
        summary=summary,
        messages=messages,
        languages=languages,
        consolidation_scope=_CONSOLIDATION.get(_fold(label or ""), "UNKNOWN"),
        consolidation_label=label,
        year=int(year) if re.fullmatch(r"\d{4}", year) else None,
        period_label=period_label,
        period_semantics=None if semantics is None else semantics.value,
        related_disclosure_id=related if _INDEX.match(related) else None,
        attachments=attachments,
        is_financial_report=(disclosure_type or "").upper() == "FR",
    )
