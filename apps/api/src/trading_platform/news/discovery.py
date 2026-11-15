"""Discovery (M9.8, M9.30): GDELT finds URLs to look at; it is never an authority.

GDELT's DOC API answers a question ("articles that mention X in the last day") with a list of links
and headlines. That is useful for finding what the official sources and our own feeds do not carry:
coverage spikes, geopolitical stories, a company's name in unexpected places, and candidates for
cross-source corroboration. It is not a source of record, so:

* what it finds enters as a news item of the source ``gdelt`` (authority ``NEWS_AGGREGATOR``,
  metadata only) flagged ``DISCOVERY``; it is never turned into a market event (``event_typing``
  skips it), and a headline found this way proves nothing the publisher has not itself published;
* the time GDELT gives (``seendate``) is when GDELT first saw the link, an upper bound on when it
  was published, kept as a claim with its original text; the time that counts is when this system
  first saw it, as for every item (M9.14);
* an AI may add queries of the research class only (``AI_RESEARCH``), at most ten, small and slow,
  and what they find is also flagged ``RESEARCH_CANDIDATE`` (M9.30): material discovered by a model
  is a candidate for a person to look at, not a fact and not a feature;
* a query is never "everything" (M9.8): it needs terms that are not just "news" or "market", a
  bounded look-back from a closed list and a bounded size; operators are not typed into the terms
  (the domain filter is a field), so a query cannot widen itself.

Queries run after the official feeds in every cycle, highest class first, a few per cycle, with a
gap between requests to the host and a time budget (``plan_cycle``, ``run_discovery``): the research
class runs last and at most once a cycle, so it can never take a slot a higher class needs or delay
official ingestion.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import quote, urlencode, urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.audit.repository import AuditRepository
from trading_platform.audit.service import AuditEventName, build_audit_event
from trading_platform.core.clock import Clock
from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news.collector import FeedSpec, PollPolicy, PollResult, poll_feed
from trading_platform.news.feeds import MAX_FEED_BYTES, FeedParseError, ParsedFeed
from trading_platform.news.ingestion import IncomingItem
from trading_platform.news.models import NewsDiscoveryQuery, NewsSource, SourceCursor
from trading_platform.news.taxonomy import (
    DISCOVERY_CLASSES,
    DISCOVERY_PRIORITY,
    DISCOVERY_SOURCE_IDS,
    DISCOVERY_TIMESPANS,
    QUERY_ORIGINS,
)

SOURCE_ID = "gdelt"
DISCOVERY_SOURCES = DISCOVERY_SOURCE_IDS
HOST = "api.gdeltproject.org"
DOC_URL = f"https://{HOST}/api/v2/doc/doc"
MIN_GAP = timedelta(seconds=5)  # between two requests to GDELT, whoever asks (our politeness)
MAX_PER_CYCLE = 6
MAX_AI_PER_CYCLE = 1
CYCLE_BUDGET = timedelta(minutes=2)  # discovery gives up for this cycle after this long
MAX_AI_QUERIES = 10
AI_MAX_RECORDS = 50
AI_MIN_INTERVAL_MINUTES = 60
AI_TIMESPANS = ("15min", "1h", "6h", "24h")
MAX_QUERY_CHARS = 200
MAX_ARTICLES = 250  # GDELT's own ceiling for one article list
MAX_NOTE = 500
# One try per query per cycle: a lead source is not worth waiting out a rate limit inside a cycle
# (that would hold up whatever runs next); a refusal opens the circuit for as long as GDELT asked
# and the next cycle after it tries again.
POLICY = PollPolicy(max_attempts=1)

# words that make a query "the whole market" however it is quoted
BROAD_TERMS = frozenset(
    "news market markets stock stocks world global economy economic business today finance "
    "financial headlines latest breaking update updates report reports and the for with".split()
)
_ALLOWED_CHARS = re.compile(r"^[\w\s\"'().,&\-]+$")
_DOMAIN = re.compile(r"^(?=.{4,100}$)([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$")
_SEENDATE = re.compile(r"^\d{8}T\d{6}Z$")


class DiscoveryError(ValueError):
    """A query is refused (too broad, too big, not allowed to this origin) or cannot be found."""


def _aware(now: datetime) -> None:
    if now.tzinfo is None:
        raise DiscoveryError("the time must include a time zone")


def validate_terms(text: str) -> str:
    """The query terms, tidied, or a refusal. A query that could return the whole world's news is
    not allowed to be written (M9.8: "do not issue one unlimited whole-market query")."""

    terms = " ".join(text.split())
    if len(terms) < 3 or len(terms) > MAX_QUERY_CHARS:
        raise DiscoveryError(f"a query is 3 to {MAX_QUERY_CHARS} characters")
    if _ALLOWED_CHARS.match(terms) is None:
        raise DiscoveryError(
            "a query is words, quotes and brackets only: search operators (anything with ':') are"
            " set by the fields, not typed into the terms"
        )
    if terms.count('"') % 2 or terms.count("(") != terms.count(")"):
        raise DiscoveryError("the quotes and brackets in the query do not close")
    words = re.findall(r"[^\W_]{3,}", terms.lower())  # "or" is too short; "and" is broad
    if not any(w not in BROAD_TERMS for w in words):
        raise DiscoveryError(
            "that query names nothing in particular ('news', 'market' and the like match the"
            " whole world): name a company, a place, a person or a topic"
        )
    return terms


def validate_domain(domain: str | None) -> str | None:
    if domain is None:
        return None
    value = domain.strip().lower()
    if _DOMAIN.match(value) is None:
        raise DiscoveryError("the domain is a host name such as reuters.com")
    return value


def _note(text: str | None) -> str | None:
    if text is None or not text.strip():
        return None
    value = " ".join(text.split())
    if len(value) > MAX_NOTE:
        raise DiscoveryError(f"the note is at most {MAX_NOTE} characters")
    return value


def _audit(
    session: AsyncSession,
    event: AuditEventName,
    row: NewsDiscoveryQuery,
    now: datetime,
    **more: object,
) -> None:
    AuditRepository(session).add(
        build_audit_event(
            event,
            occurred_at=now,
            outcome="success",
            severity="info",
            actor_type="cli",
            resource_type="news_discovery_query",
            resource_id=str(row.query_id),
            metadata={
                "query_class": row.query_class,
                "query": row.query_text,
                "domain": row.domain,
                "origin": row.origin,
                **more,
            },
        )
    )


async def add_query(
    session: AsyncSession,
    *,
    query_class: str,
    terms: str,
    domain: str | None = None,
    timespan: str = "24h",
    max_records: int = 50,
    interval_minutes: int = 60,
    origin: str = "PERSON",
    note: str | None = None,
    now: datetime,
) -> NewsDiscoveryQuery:
    """Register a standing question. Audited in the same transaction."""

    _aware(now)
    if query_class not in DISCOVERY_CLASSES:
        raise DiscoveryError(f"the class is one of {', '.join(DISCOVERY_CLASSES)}")
    if origin not in QUERY_ORIGINS:
        raise DiscoveryError(f"the origin is one of {', '.join(QUERY_ORIGINS)}")
    if timespan not in DISCOVERY_TIMESPANS:
        raise DiscoveryError(f"the look-back is one of {', '.join(DISCOVERY_TIMESPANS)}")
    if not 1 <= max_records <= MAX_ARTICLES:
        raise DiscoveryError(f"a query returns 1 to {MAX_ARTICLES} articles")
    if interval_minutes < 15:
        raise DiscoveryError("a query runs at most every 15 minutes (GDELT updates that often)")
    if origin == "AI":
        if query_class != "AI_RESEARCH":
            raise DiscoveryError("an AI may only add queries of the AI_RESEARCH class")
        if max_records > AI_MAX_RECORDS or interval_minutes < AI_MIN_INTERVAL_MINUTES:
            raise DiscoveryError(
                f"AI research queries return at most {AI_MAX_RECORDS} articles and run at most"
                f" every {AI_MIN_INTERVAL_MINUTES} minutes"
            )
        if timespan not in AI_TIMESPANS:
            raise DiscoveryError("AI research queries look back at most 24 hours")
        active = len(
            (
                await session.execute(
                    select(NewsDiscoveryQuery.query_id).where(
                        NewsDiscoveryQuery.origin == "AI", NewsDiscoveryQuery.enabled.is_(True)
                    )
                )
            ).all()
        )
        if active >= MAX_AI_QUERIES:
            raise DiscoveryError(f"there are already {MAX_AI_QUERIES} active AI research queries")
    text = validate_terms(terms)
    host = validate_domain(domain)
    clash = (
        await session.execute(
            select(NewsDiscoveryQuery.query_id).where(
                NewsDiscoveryQuery.query_class == query_class,
                NewsDiscoveryQuery.query_text == text,
                NewsDiscoveryQuery.domain.is_(None)
                if host is None
                else NewsDiscoveryQuery.domain == host,
            )
        )
    ).first()
    if clash is not None:
        raise DiscoveryError("that query already exists in that class")
    row = NewsDiscoveryQuery(
        query_id=uuid.uuid4(),
        query_class=query_class,
        query_text=text,
        domain=host,
        timespan=timespan,
        max_records=max_records,
        interval_minutes=interval_minutes,
        origin=origin,
        note=_note(note),
        enabled=True,
        created_at=now,
    )
    session.add(row)
    _audit(session, AuditEventName.NEWS_DISCOVERY_QUERY_ADDED, row, now)
    await session.flush()
    return row


async def set_enabled(
    session: AsyncSession, query_id: uuid.UUID, *, enabled: bool, note: str, now: datetime
) -> NewsDiscoveryQuery:
    """Switch a query off (with a reason) or back on. Never deleted."""

    _aware(now)
    row = (
        await session.execute(
            select(NewsDiscoveryQuery)
            .where(NewsDiscoveryQuery.query_id == query_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        raise DiscoveryError(f"no query {query_id}")
    reason = _note(note)
    if reason is None:
        raise DiscoveryError("say why in a note")
    if row.enabled == enabled:
        raise DiscoveryError("the query is already " + ("on" if enabled else "off"))
    if enabled and row.origin == "AI":
        active = len(
            (
                await session.execute(
                    select(NewsDiscoveryQuery.query_id).where(
                        NewsDiscoveryQuery.origin == "AI", NewsDiscoveryQuery.enabled.is_(True)
                    )
                )
            ).all()
        )
        if active >= MAX_AI_QUERIES:
            raise DiscoveryError(f"there are already {MAX_AI_QUERIES} active AI research queries")
    row.enabled = enabled
    row.disabled_at = None if enabled else now
    row.disabled_note = None if enabled else reason
    _audit(
        session, AuditEventName.NEWS_DISCOVERY_QUERY_CHANGED, row, now, enabled=enabled, note=reason
    )
    await session.flush()
    return row


async def list_queries(session: AsyncSession) -> list[NewsDiscoveryQuery]:
    return list(
        (
            await session.execute(
                select(NewsDiscoveryQuery).order_by(
                    NewsDiscoveryQuery.created_at, NewsDiscoveryQuery.query_id
                )
            )
        )
        .scalars()
        .all()
    )


async def ensure_discovery_source(session: AsyncSession) -> None:
    """The ``gdelt`` source row: an aggregator whose items carry metadata only. An existing row is
    left as it is, so a source the owner switched off stays off."""

    if await session.get(NewsSource, SOURCE_ID) is None:
        session.add(
            NewsSource(
                source_id=SOURCE_ID,
                display_name="GDELT (discovery only)",
                authority_class="NEWS_AGGREGATOR",
                copyright_policy="METADATA_ONLY",
            )
        )
        await session.flush()


def query_url(query: NewsDiscoveryQuery) -> str:
    """The DOC API request for a query (M0.19.3, M0.19.4). The same query is the same URL, so it is
    its own key in ``source_cursors`` and the raw observation names the query that found a link."""

    terms = query.query_text + (f" domainis:{query.domain}" if query.domain else "")
    params = [
        ("query", terms),
        ("mode", "artlist"),
        ("maxrecords", str(query.max_records)),
        ("timespan", query.timespan),
        ("sort", "datedesc"),
        ("format", "json"),
    ]
    return f"{DOC_URL}?{urlencode(params, quote_via=quote)}"


def flags_for(query_class: str) -> tuple[str, ...]:
    """What marks an item as found by discovery, and (for the research class) as a candidate."""

    base = ("DISCOVERY", f"DISCOVERY_{query_class}")
    return (*base, "RESEARCH_CANDIDATE") if query_class == "AI_RESEARCH" else base


def parse_gdelt(query_class: str) -> Callable[[bytes], ParsedFeed]:
    """A parser for the answers to queries of one class (the class decides the flags)."""

    flags = flags_for(query_class)

    def parse(content: bytes) -> ParsedFeed:
        if len(content) > MAX_FEED_BYTES:
            raise FeedParseError("the answer is larger than the size limit")
        try:
            document = json.loads(content)
        except (ValueError, UnicodeDecodeError) as exc:
            # GDELT answers a refused or malformed query with a sentence, not JSON
            shown = " ".join(content[:120].decode("utf-8", "replace").split())
            raise FeedParseError(
                f"GDELT did not answer with a list of articles: {shown!r}"
            ) from exc
        if not isinstance(document, dict):
            raise FeedParseError("GDELT's answer is not an object")
        articles = document.get("articles", [])
        if not isinstance(articles, list):
            raise FeedParseError("GDELT's 'articles' is not a list")
        items: list[IncomingItem] = []
        skipped = 0
        for article in articles[:MAX_ARTICLES]:
            item = _article(article, flags)
            if item is None:
                skipped += 1
            else:
                items.append(item)
        return ParsedFeed("GDELT_DOC", None, None, tuple(items), skipped)

    return parse


def _article(article: object, flags: tuple[str, ...]) -> IncomingItem | None:
    if not isinstance(article, dict):
        return None
    url, title = article.get("url"), article.get("title")
    if not isinstance(url, str) or not isinstance(title, str) or not title.strip():
        return None
    if urlsplit(url).scheme not in ("http", "https"):
        return None
    seen = article.get("seendate")
    published = seen if isinstance(seen, str) and _SEENDATE.match(seen) else None
    domain, language, country = (
        str(article.get(k) or "") for k in ("domain", "language", "sourcecountry")
    )
    return IncomingItem(
        title=title,
        source_item_id="gdelt:" + hashlib.sha256(url.strip().encode()).hexdigest()[:40],
        url=url,
        summary=" · ".join(part for part in (domain, language, country) if part) or None,
        published_at=None if published is None else _iso(published),
        flags=flags,
    )


def _iso(seendate: str) -> str:
    """``20261019T120000Z`` as ``2026-10-19T12:00:00Z``: GDELT states UTC, so the zone is stated."""

    return (
        f"{seendate[0:4]}-{seendate[4:6]}-{seendate[6:8]}T"
        f"{seendate[9:11]}:{seendate[11:13]}:{seendate[13:15]}Z"
    )


def plan_cycle(
    queries: Sequence[NewsDiscoveryQuery],
    last_attempt: Mapping[uuid.UUID, datetime | None],
    now: datetime,
    *,
    per_cycle: int = MAX_PER_CYCLE,
    ai_per_cycle: int = MAX_AI_PER_CYCLE,
) -> list[NewsDiscoveryQuery]:
    """The queries to run now, in order: the ones whose interval has passed, highest class first
    (never-run first, then longest-waiting), at most ``per_cycle``; research at most
    ``ai_per_cycle``. Research sorts last, so it only takes a slot nothing else wants."""

    floor = datetime.min.replace(tzinfo=now.tzinfo)
    due = [
        q
        for q in queries
        if q.enabled
        and (
            last_attempt.get(q.query_id) is None
            or now - (last_attempt[q.query_id] or floor) >= timedelta(minutes=q.interval_minutes)
        )
    ]
    due.sort(
        key=lambda q: (
            DISCOVERY_PRIORITY[q.query_class],
            last_attempt.get(q.query_id) or floor,
            q.created_at,
            str(q.query_id),
        )
    )
    chosen: list[NewsDiscoveryQuery] = []
    research = 0
    for query in due:
        if len(chosen) >= per_cycle:
            break
        if query.query_class == "AI_RESEARCH":
            if research >= ai_per_cycle:
                continue
            research += 1
        chosen.append(query)
    return chosen


@dataclass(frozen=True)
class DiscoveryEntry:
    query: NewsDiscoveryQuery
    result: PollResult


async def run_discovery(
    factory: async_sessionmaker[AsyncSession],
    store: RawArtifactStore,
    fetcher: HttpDirectoryFetcher,
    *,
    clock: Clock,
    force: bool = False,
    only_class: str | None = None,
    per_cycle: int = MAX_PER_CYCLE,
    budget: timedelta = CYCLE_BUDGET,
    gap: timedelta = MIN_GAP,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> list[DiscoveryEntry]:
    """Run the queries that are due once, highest class first, with a gap between requests and a
    time budget. Returns what happened to each. Call it AFTER the official feeds of the cycle."""

    started = clock.now()
    async with factory() as session:
        await ensure_discovery_source(session)
        source = await session.get(NewsSource, SOURCE_ID)
        await session.commit()
        if source is None or not source.enabled:
            return []  # the owner switched discovery off
    async with factory() as session:
        queries = [
            q
            for q in await list_queries(session)
            if q.enabled and (only_class is None or q.query_class == only_class)
        ]
        if not queries:
            return []
        cursors = {
            c.feed_url: c
            for c in (
                await session.execute(
                    select(SourceCursor).where(SourceCursor.source_id == SOURCE_ID)
                )
            )
            .scalars()
            .all()
        }
    attempts = {
        q.query_id: (cursors[query_url(q)].last_attempt_at if query_url(q) in cursors else None)
        for q in queries
    }
    chosen = plan_cycle(queries, {} if force else attempts, started, per_cycle=per_cycle)
    entries: list[DiscoveryEntry] = []
    last_request: datetime | None = None
    for query in chosen:
        wait = 0.0
        if last_request is not None:
            wait = max(0.0, (last_request + gap - clock.now()).total_seconds())
        if clock.now() + timedelta(seconds=wait) - started >= budget:
            break  # the rest wait for the next cycle: discovery never holds up the official feeds
        if wait > 0:
            await sleep(wait)
        last_request = clock.now()
        spec = FeedSpec(
            SOURCE_ID,
            query_url(query),
            parse=parse_gdelt(query.query_class),
            content_type="application/json",
        )
        entries.append(
            DiscoveryEntry(
                query,
                await poll_feed(
                    factory, store, fetcher, spec, clock=clock, sleep=sleep, policy=POLICY
                ),
            )
        )
    return entries


__all__ = [
    "AI_MAX_RECORDS",
    "BROAD_TERMS",
    "DISCOVERY_SOURCES",
    "DOC_URL",
    "HOST",
    "MAX_AI_QUERIES",
    "MIN_GAP",
    "SOURCE_ID",
    "DiscoveryEntry",
    "DiscoveryError",
    "add_query",
    "ensure_discovery_source",
    "flags_for",
    "list_queries",
    "parse_gdelt",
    "plan_cycle",
    "query_url",
    "run_discovery",
    "set_enabled",
    "validate_domain",
    "validate_terms",
]
