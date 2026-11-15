"""The news source registry (M9.42 step 2): which sources exist, how far each is trusted, and how.

``config/news_sources.yaml`` is the authority. This module validates it strictly (an unknown key, a
bad URL, a bad zone or an unexplained payload policy is an error, not a shrug) and writes it to the
``news_sources`` table. A source that is not in the file is DISABLED in the database rather than
deleted, because the items it produced are still evidence.

Rules the file must obey:

* feed URLs are https and name a host; the host list handed to the fetcher is derived from them, so
  a source cannot be polled at a host nobody wrote down
* ``copyright_policy: STORE_PAYLOAD`` needs a ``terms_note``: keeping a publisher's bytes is a
  decision about rights and the file records the basis for it (ADR-0032)
* a poll interval below a minute is refused: this is a polite poller, not a firehose
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.news.derived import DERIVED_SOURCES
from trading_platform.news.models import AUTHORITY_CLASSES, COPYRIGHT_POLICIES, NewsSource
from trading_platform.news.taxonomy import EVENT_TYPES

MIN_INTERVAL_SECONDS = 60


class FeedConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str
    poll_interval_seconds: int = Field(default=600)
    summary_chars: int = Field(default=1000, ge=0, le=5000)
    # what every item of this feed is, when the feed itself says so (a feed of speeches, of CPI
    # releases): the first rung of M9.20. Leave it out for a feed that mixes kinds of item
    default_event_type: str | None = None

    @field_validator("default_event_type")
    @classmethod
    def _in_the_taxonomy(cls, value: str | None) -> str | None:
        if value is not None and value not in EVENT_TYPES:
            raise ValueError(f"default_event_type must be a taxonomy type, not {value!r}")
        return value

    @field_validator("url")
    @classmethod
    def _https_with_host(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("a feed URL must be https and name a host")
        if parts.username or parts.password:
            raise ValueError("a feed URL must not carry credentials")
        return value

    @field_validator("poll_interval_seconds")
    @classmethod
    def _not_a_firehose(cls, value: int) -> int:
        if value < MIN_INTERVAL_SECONDS:
            raise ValueError(f"poll at most once a minute, not every {value}s")
        return value

    @property
    def host(self) -> str:
        return (urlsplit(self.url).hostname or "").lower()


class SourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    display_name: str = Field(min_length=1)
    authority_class: str
    copyright_policy: str = "METADATA_ONLY"
    terms_note: str | None = None
    declared_timezone: str | None = None
    enabled: bool = True
    feeds: list[FeedConfig] = Field(min_length=1)

    @field_validator("authority_class")
    @classmethod
    def _known_authority(cls, value: str) -> str:
        if value not in AUTHORITY_CLASSES:
            raise ValueError(f"authority_class must be one of {', '.join(AUTHORITY_CLASSES)}")
        return value

    @field_validator("copyright_policy")
    @classmethod
    def _known_policy(cls, value: str) -> str:
        if value not in COPYRIGHT_POLICIES:
            raise ValueError(f"copyright_policy must be one of {', '.join(COPYRIGHT_POLICIES)}")
        return value

    @field_validator("declared_timezone")
    @classmethod
    def _real_zone(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError(f"unknown time zone {value!r}") from exc
        return value

    @model_validator(mode="after")
    def _payload_needs_a_basis(self) -> SourceConfig:
        if self.copyright_policy == "STORE_PAYLOAD" and not (self.terms_note or "").strip():
            raise ValueError(
                "STORE_PAYLOAD needs a terms_note saying why keeping the bytes is allowed"
            )
        urls = [f.url for f in self.feeds]
        if len(set(urls)) != len(urls):
            raise ValueError("a feed is listed twice")
        return self


class NewsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int
    user_agent: str = Field(min_length=10)
    sources: list[SourceConfig]

    @model_validator(mode="after")
    def _unique_sources(self) -> NewsConfig:
        ids = [s.source_id for s in self.sources]
        if len(set(ids)) != len(ids):
            raise ValueError("a source_id is listed twice")
        reserved = sorted(set(ids) & set(DERIVED_SOURCES))
        if reserved:
            raise ValueError(
                f"{', '.join(reserved)} is built in (it is not polled), so it cannot be listed here"
            )
        if self.version != 1:
            raise ValueError(f"unsupported news_sources version {self.version}")
        return self

    def enabled_sources(self) -> list[SourceConfig]:
        return [s for s in self.sources if s.enabled]

    def allowed_hosts(self) -> set[str]:
        return {f.host for s in self.enabled_sources() for f in s.feeds}


def load_news_config(path: Path | str) -> NewsConfig:
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"cannot read the news source config: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"the news source config is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("the news source config must be a mapping")
    return NewsConfig.model_validate(raw)


@dataclass(frozen=True)
class SyncResult:
    created: int
    updated: int
    unchanged: int
    disabled: tuple[str, ...]  # in the database but no longer in the file


async def sync_sources(session: AsyncSession, config: NewsConfig) -> SyncResult:
    existing = {s.source_id: s for s in (await session.execute(select(NewsSource))).scalars()}
    created = updated = unchanged = 0
    for source in config.sources:
        wanted = {
            "display_name": source.display_name,
            "authority_class": source.authority_class,
            "copyright_policy": source.copyright_policy,
            "declared_timezone": source.declared_timezone,
            "enabled": source.enabled,
        }
        row = existing.get(source.source_id)
        if row is None:
            session.add(NewsSource(source_id=source.source_id, **wanted))
            created += 1
            continue
        changed = [k for k, v in wanted.items() if getattr(row, k) != v]
        for key in changed:
            setattr(row, key, wanted[key])
        updated += bool(changed)
        unchanged += not changed
    listed = {s.source_id for s in config.sources} | set(DERIVED_SOURCES)  # built in, not polled
    gone = tuple(sorted(sid for sid, row in existing.items() if sid not in listed and row.enabled))
    for sid in gone:
        existing[sid].enabled = False  # its items stay: they are still evidence
    await session.flush()
    return SyncResult(created, updated, unchanged, gone)
