"""Raw GDELT DOC 2.0 API response models (confirmed live 2026-09-13)."""

from __future__ import annotations

from pydantic import Field

from trading_platform.data_sources.raw_model import RawProviderModel


class GdeltArticle(RawProviderModel):
    url: str
    url_mobile: str = ""
    title: str
    seendate: str
    socialimage: str = ""
    domain: str
    language: str
    sourcecountry: str = Field(default="")


class GdeltArticleListResponse(RawProviderModel):
    articles: list[GdeltArticle] = []
