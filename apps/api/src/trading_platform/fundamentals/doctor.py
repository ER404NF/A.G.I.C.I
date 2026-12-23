"""``trading-platform fundamentals doctor`` (M8.111): one line per capability.

Most lines RUN the capability on a tiny built-in input. A line that needs a database or a browser
checks that its regression tests are present and says so; the doctor never claims they passed.
Nothing here contacts a regulator.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

from trading_platform.core.config import sec_user_agent
from trading_platform.data_sources.providers.mkk.models import DisclosureDetail
from trading_platform.data_sources.providers.sec.fair_access import SEC_SAFE_REQUESTS_PER_SECOND
from trading_platform.fundamentals.documents import extract_html
from trading_platform.fundamentals.domain.filings import FilingIdentityError, sec_document_url
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.fundamentals.normalization.derivations import FlowFact, derive_quarters
from trading_platform.fundamentals.normalization.mappings import MAPPING_VERSION, METRICS
from trading_platform.fundamentals.normalization.periods import PeriodSemantics
from trading_platform.fundamentals.normalization.pointintime import knowledge_start
from trading_platform.fundamentals.sources.kap.parser import KapDisclosure, parse_disclosure
from trading_platform.fundamentals.sources.sec.companyfacts import parse_companyfacts
from trading_platform.fundamentals.sources.xbrl_instance import parse_instance
from trading_platform.fundamentals.sources.xml_safety import UnsafeXmlError, parse_xml
from trading_platform.fundamentals.statements import STATEMENT_OF
from trading_platform.instruments.enums import IssuerIdentifierType


class State(StrEnum):
    PASS = "PASS"  # noqa: S105 - a check state
    WARN = "WARN"
    FAIL = "FAIL"


@dataclass(frozen=True)
class Check:
    name: str
    state: State
    detail: str


Result = tuple[State, str]

_FACTS = (
    b'{"cik": 1, "facts": {"us-gaap": {"Revenues": {"units": {"USD": [{"start": "2026-01-01",'
    b' "end": "2026-03-31", "val": 1.10, "accn": "0000000001-26-000001"}]}}}}}'
)
_INSTANCE = (
    b'<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"'
    b' xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:us-gaap="http://example.test/own">'
    b'<xbrli:context id="c"><xbrli:entity><xbrli:segment>'
    b'<xbrldi:explicitMember dimension="a:Axis">a:M</xbrldi:explicitMember>'
    b"</xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2026-03-31</xbrli:instant>"
    b'</xbrli:period></xbrli:context><xbrli:unit id="u"><xbrli:measure>x:USD</xbrli:measure>'
    b'</xbrli:unit><us-gaap:Assets contextRef="c" unitRef="u">5</us-gaap:Assets></xbrli:xbrl>'
)
_KAP = {
    "disclosureIndex": "1",
    "senderId": "m",
    "senderTitle": "Example",
    "disclosureType": "FR",
    "consolidation": "Konsolide Olmayan",
    "period": {"tr": "9 Aylık"},
    "time": "19.08.2026 18:30",
    "attachmentUrls": [{"url": "https://x.test/downloadAttachment/a1", "fileName": "a.pdf"}],
}
# capabilities whose proof needs PostgreSQL or a browser: the tests that hold them
_TESTS: dict[str, tuple[str, ...]] = {
    "SEC ticker/CIK import": ("apps/api/tests/unit/providers/sec/test_ticker_map.py",),
    "SEC submissions ingestion": (
        "apps/api/tests/integration/test_fundamentals_ingest_postgres.py",
    ),
    "ambiguity handling": ("apps/api/tests/unit/fundamentals/test_normalization_core.py",),
    "amendment lineage": ("apps/api/tests/integration/test_fundamentals_documents_postgres.py",),
    "derived metric provenance": ("apps/api/tests/unit/fundamentals/test_derived_metrics.py",),
    "SEC event store": ("apps/api/tests/unit/fundamentals/test_events.py",),
    "KAP disclosure ingestion": ("apps/api/tests/integration/test_kap_ingest_postgres.py",),
    "unified company events": ("apps/api/tests/integration/test_fundamentals_api_postgres.py",),
    "filing comparison": ("apps/api/tests/unit/fundamentals/test_diff.py",),
    "fundamentals API": ("apps/api/tests/integration/test_fundamentals_api_postgres.py",),
    "as-of API": ("apps/api/tests/integration/test_fundamentals_api_postgres.py",),
    "provenance UI": ("apps/web/src/features/fundamentals/components/fundamentals-panel.test.tsx",),
    "anti-lookahead suite": ("apps/api/tests/integration/test_fundamentals_api_postgres.py",),
    "source fixture regression": ("apps/api/tests/fixtures/data/mkk/vyk_openapi_0.0.1.json",),
}


def _require(condition: bool, detail: str) -> Result:
    return (State.PASS, detail) if condition else (State.FAIL, detail)


def _issuer_ids() -> Result:
    names = {t.value for t in IssuerIdentifierType}
    return _require({"SEC_CIK", "KAP_MEMBER_ID"} <= names, "SEC CIK and KAP member id")


def _raw_store() -> Result:
    with tempfile.TemporaryDirectory() as directory:
        store = RawArtifactStore(Path(directory))
        artifact = store.put(
            b"x",
            source="doctor",
            source_url="doctor:x",
            retrieved_at=datetime.now(UTC),
            http_status=200,
        )
        return _require(store.read(artifact) == b"x", "stored by SHA-256 and verified on read")


def _user_agent() -> Result:
    if sec_user_agent() is None:
        return State.WARN, "no SEC contact configured: no SEC request can be made (OWNER-ACTIONS 1)"
    return State.PASS, "a declared User-Agent is configured"


def _rate_limit() -> Result:
    return _require(SEC_SAFE_REQUESTS_PER_SECOND <= 10, f"{SEC_SAFE_REQUESTS_PER_SECOND} req/s")


def _archive_fetch() -> Result:
    url = sec_document_url("320193", "0000320193-26-000001", "a.htm")
    try:
        sec_document_url("320193", "0000320193-26-000001", "../x")
    except FilingIdentityError:
        return _require(
            url.startswith("https://www.sec.gov/"), "allowlisted host, plain file names"
        )
    return State.FAIL, "a path was accepted as a file name"


def _companyfacts() -> Result:
    return _require(len(parse_companyfacts(_FACTS)[1]) == 1, "parsed")


def _decimal() -> Result:
    value = parse_companyfacts(_FACTS)[1][0].value_decimal
    return _require(value == Decimal("1.10") and str(value) == "1.10", "no binary float")


def _instance() -> Result:
    fact = parse_instance(_INSTANCE, cik="1", accession="0000000001-26-000001")[0][0]
    return _require(
        fact.unit == "USD"
        and fact.dimensions == {"a:Axis": "a:M"}
        and fact.instant_date is not None,
        "unit, instant and dimension kept",
    )


def _custom_tags() -> Result:
    fact = parse_instance(_INSTANCE, cik="1", accession="0000000001-26-000001")[0][0]
    return _require(fact.is_custom_concept, "an extension using a standard prefix stays custom")


def _registry() -> Result:
    return _require(len(METRICS) == 20, f"{len(METRICS)} canonical metrics")


def _mappings() -> Result:
    return _require(bool(MAPPING_VERSION), f"mapping version {MAPPING_VERSION}")


def _quarters() -> Result:
    def flow(semantics: PeriodSemantics, end: date, value: int) -> FlowFact:
        return FlowFact(
            "revenue", "USD", date(2026, 1, 1), end, semantics, Decimal(value), str(value), "a",
            datetime(2026, 8, 1, tzinfo=UTC),
        )  # fmt: skip

    found = derive_quarters(
        [
            flow(PeriodSemantics.QUARTER_ONLY, date(2026, 3, 31), 100),
            flow(PeriodSemantics.YTD_2Q, date(2026, 6, 30), 250),
        ]
    ).derived
    return _require([d.value for d in found] == [Decimal(150)], "Q2 = H1 - Q1")


def _knowledge() -> Result:
    seen = datetime(2026, 5, 2, tzinfo=UTC)
    return _require(
        knowledge_start(seen - timedelta(days=1), seen) == seen,
        "knowable only once both accepted and observed",
    )


def _statements() -> Result:
    missing = set(METRICS) - set(STATEMENT_OF) - {"shares_outstanding"}
    return _require(not missing, f"every metric has a statement; unplaced: {sorted(missing)}")


def _kap(check: Callable[[KapDisclosure], bool], detail: str) -> Callable[[], Result]:
    def run() -> Result:
        item = parse_disclosure(DisclosureDetail.model_validate(_KAP))
        return _require(check(item), detail)

    return run


def _parser_security() -> Result:
    try:
        parse_xml(b'<!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>')
    except UnsafeXmlError:
        text = " ".join(c.text for c in extract_html(b"<p>ok</p><script>bad()</script>"))
        return _require(text == "ok", "DTDs refused; scripts dropped")
    return State.FAIL, "a DTD with an entity was accepted"


def _kap_review() -> Result:
    return (
        State.WARN,
        "parser written from the published contract; no live response has been seen (OWNER 2f)",
    )


def _tests(root: Path, name: str) -> Result:
    missing = [p for p in _TESTS[name] if not (root / p).is_file()]
    if missing:
        return State.FAIL, f"missing regression tests: {missing}"
    return State.PASS, "regression tests present (run the test suite to execute them)"


def find_repository_root() -> Path:
    for candidate in (Path.cwd(), *Path(__file__).resolve().parents):
        if (candidate / "spec" / "milestones" / "M08.md").is_file():
            return candidate
    return Path.cwd()


def run_doctor(root: Path | None = None) -> list[Check]:
    root = root or find_repository_root()
    live: list[tuple[str, Callable[[], Result] | None]] = [
        ("issuer external IDs", _issuer_ids),
        ("raw artifact hashing/storage", _raw_store),
        ("SEC declared User-Agent", _user_agent),
        ("SEC rate limiter", _rate_limit),
        ("SEC ticker/CIK import", None),
        ("SEC submissions ingestion", None),
        ("SEC archive document fetch", _archive_fetch),
        ("SEC companyfacts ingestion", _companyfacts),
        ("Decimal fact storage", _decimal),
        ("units/periods/dimensions", _instance),
        ("canonical metric registry", _registry),
        ("versioned mappings", _mappings),
        ("custom-tag preservation", _custom_tags),
        ("ambiguity handling", None),
        ("quarter/YTD normalization", _quarters),
        ("amendment lineage", None),
        ("point-in-time knowledge model", _knowledge),
        ("statement assembly", _statements),
        ("derived metric provenance", None),
        ("SEC event store", None),
        ("KAP source adapter", _kap(lambda i: i.disclosure_id == "1", "disclosure parsed")),
        ("KAP disclosure ingestion", None),
        (
            "KAP financial report ingestion",
            _kap(lambda i: i.is_financial_report, "report metadata only: no financial facts"),
        ),
        (
            "KAP attachment preservation",
            _kap(lambda i: i.attachments[0].attachment_id == "a1", "API download path only"),
        ),
        (
            "KAP consolidation/currency/period semantics",
            _kap(
                lambda i: (
                    (i.consolidation_scope, i.period_semantics) == ("UNCONSOLIDATED", "YTD_3Q")
                ),
                "consolidation and period; currency and scale are NOT read",
            ),
        ),
        ("unified company events", None),
        ("filing comparison", None),
        ("fundamentals API", None),
        ("as-of API", None),
        ("provenance UI", None),
        ("parser security suite", _parser_security),
        ("anti-lookahead suite", None),
        ("source fixture regression", None),
        ("KAP public source contract review", _kap_review),
    ]
    checks: list[Check] = []
    for name, run in live:
        try:
            state, detail = run() if run is not None else _tests(root, name)
        except Exception as exc:  # noqa: BLE001 - a broken capability is a FAIL line, not a crash
            state, detail = State.FAIL, f"{type(exc).__name__}: {exc}"
        if name.startswith("KAP financial report") or name.startswith("KAP consolidation"):
            state = State.WARN if state is State.PASS else state  # partial by design, said above
        checks.append(Check(name, state, detail))
    return checks


def exit_code(checks: list[Check]) -> int:
    return 1 if any(c.state is State.FAIL for c in checks) else 0
