"""M0.38: the on-disk response cache, and what the SEC client lets into it."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from trading_platform.data_sources.cache import FileResponseCache
from trading_platform.data_sources.providers.sec.client import SecEdgarProvider
from trading_platform.data_sources.providers.sec.fair_access import (
    COMPANY_FACTS_TTL,
    NOT_CACHED,
    SecHttpClient,
    cache_rule,
    decode_body,
)

T0 = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)
DOC = "https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/aapl-20250927.htm"
FACTS = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json"
SUBMISSIONS = "https://data.sec.gov/submissions/CIK0000320193.json"


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


# ---- the cache itself ---------------------------------------------------------------------------


def test_a_stored_response_is_read_back_exactly(tmp_path: Path) -> None:
    cache = FileResponseCache(tmp_path, now=Clock())
    cache.put(DOC, b"<html>\xff raw bytes</html>", content_type="text/html; charset=utf-8")
    hit = cache.get(DOC, max_age=None)
    assert hit is not None
    assert hit.body == b"<html>\xff raw bytes</html>" and hit.url == DOC
    assert hit.content_type == "text/html; charset=utf-8" and hit.fetched_at == T0


def test_an_unknown_url_is_a_miss(tmp_path: Path) -> None:
    assert FileResponseCache(tmp_path).get(DOC, max_age=None) is None


def test_an_entry_older_than_its_ttl_is_a_miss_but_none_means_forever(tmp_path: Path) -> None:
    clock = Clock()
    cache = FileResponseCache(tmp_path, now=clock)
    cache.put(FACTS, b"{}")
    clock.now = T0 + timedelta(minutes=59)
    assert cache.get(FACTS, max_age=timedelta(hours=1)) is not None
    clock.now = T0 + timedelta(hours=1)
    assert cache.get(FACTS, max_age=timedelta(hours=1)) is None  # a stale answer is never served
    clock.now = T0 + timedelta(days=3650)
    assert cache.get(FACTS, max_age=None) is not None


def test_an_edited_body_is_a_miss_not_a_wrong_answer(tmp_path: Path) -> None:
    cache = FileResponseCache(tmp_path)
    cache.put(DOC, b"original")
    body_path, _ = cache._paths(DOC)  # noqa: SLF001
    body_path.write_bytes(b"tampered")
    assert cache.get(DOC, max_age=None) is None


def test_a_truncated_body_is_a_miss(tmp_path: Path) -> None:
    cache = FileResponseCache(tmp_path)
    cache.put(DOC, b"0123456789")
    body_path, _ = cache._paths(DOC)  # noqa: SLF001
    body_path.write_bytes(b"01234")
    assert cache.get(DOC, max_age=None) is None


@pytest.mark.parametrize("damage", ["missing_meta", "missing_body", "bad_json", "wrong_url"])
def test_a_damaged_entry_is_a_miss(tmp_path: Path, damage: str) -> None:
    cache = FileResponseCache(tmp_path)
    cache.put(DOC, b"body")
    body_path, meta_path = cache._paths(DOC)  # noqa: SLF001
    if damage == "missing_meta":
        meta_path.unlink()
    elif damage == "missing_body":
        body_path.unlink()
    elif damage == "bad_json":
        meta_path.write_text("{not json", encoding="utf-8")
    else:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["url"] = "https://www.sec.gov/other"
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
    assert cache.get(DOC, max_age=None) is None


def test_a_timestamp_without_a_zone_is_a_miss(tmp_path: Path) -> None:
    cache = FileResponseCache(tmp_path)
    cache.put(DOC, b"body")
    _, meta_path = cache._paths(DOC)  # noqa: SLF001
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["fetched_at"] = "2026-11-03T12:00:00"
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    assert cache.get(DOC, max_age=None) is None


def test_a_second_put_replaces_the_first_and_leaves_no_temporary_files(tmp_path: Path) -> None:
    cache = FileResponseCache(tmp_path)
    cache.put(DOC, b"first")
    cache.put(DOC, b"second")
    assert cache.get(DOC, max_age=None).body == b"second"  # type: ignore[union-attr]
    assert not list(tmp_path.rglob("*.tmp"))


def test_delete_removes_the_entry(tmp_path: Path) -> None:
    cache = FileResponseCache(tmp_path)
    cache.put(DOC, b"x")
    cache.delete(DOC)
    cache.delete(DOC)  # twice is fine
    assert cache.get(DOC, max_age=None) is None


def test_the_key_is_the_url_and_only_the_url(tmp_path: Path) -> None:
    assert FileResponseCache.key(DOC) != FileResponseCache.key(DOC + "x")
    cache = FileResponseCache(tmp_path)
    cache.put(DOC, b"x")
    assert "contact" not in "".join(p.read_text(errors="ignore") for p in tmp_path.rglob("*.json"))


# ---- which SEC URLs may be cached ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "cacheable", "max_age"),
    [
        (DOC, True, None),
        ("https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/R2.htm", True, None),
        (FACTS, True, COMPANY_FACTS_TTL),
        (SUBMISSIONS, False, None),
        ("https://www.sec.gov/files/company_tickers.json", False, None),
        ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent", False, None),
        (
            "https://www.sec.gov/Archives/edgar/data/320193/",
            False,
            None,
        ),  # a listing, not a document
        ("https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/", False, None),
        ("https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip", False, None),
    ],
)
def test_only_documents_and_company_facts_may_be_cached(
    url: str, cacheable: bool, max_age: timedelta | None
) -> None:
    rule = cache_rule(url)
    assert rule.cacheable is cacheable and rule.max_age == max_age
    if not cacheable:
        assert rule == NOT_CACHED


def test_company_facts_are_reused_for_one_hour() -> None:
    assert COMPANY_FACTS_TTL == timedelta(hours=1)


def test_a_cached_body_is_decoded_with_the_charset_the_server_declared() -> None:
    assert decode_body("café".encode("latin-1"), "text/html; charset=ISO-8859-1") == "café"
    assert decode_body("café".encode(), "text/html") == "café"
    assert decode_body(b"abc", "text/html; charset=no-such-charset") == "abc"
    assert decode_body(b"\xff", None) == "�"


# ---- the SEC client with a cache ----------------------------------------------------------------


def client(tmp_path: Path, handler, clock: Clock | None = None) -> SecHttpClient:  # type: ignore[no-untyped-def]
    return SecHttpClient(
        app_name="App",
        contact_email="x@example.test",
        transport=httpx.MockTransport(handler),
        cache=FileResponseCache(tmp_path, now=clock or Clock()),
        sleep=lambda s: None,
    )


def test_a_filing_document_is_fetched_once_and_then_read_from_disk(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, content=b"<html>10-K</html>", headers={"content-type": "text/html"}
        )

    http = client(tmp_path, handler)
    assert http.get_bytes(DOC) == b"<html>10-K</html>"
    assert http.get_text(DOC) == "<html>10-K</html>"
    assert http.get_bytes(DOC) == b"<html>10-K</html>"
    assert len(seen) == 1


def test_the_cache_outlives_the_client(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"doc")

    assert client(tmp_path, handler).get_bytes(DOC) == b"doc"
    assert client(tmp_path, handler).get_bytes(DOC) == b"doc"
    assert len(seen) == 1


def test_company_facts_are_refetched_after_an_hour(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"cik": 320193, "n": len(seen)})

    clock = Clock()
    http = client(tmp_path, handler, clock)
    assert http.get_json(FACTS)["n"] == 1
    clock.now = T0 + timedelta(minutes=30)
    assert http.get_json(FACTS)["n"] == 1  # still fresh
    clock.now = T0 + timedelta(hours=1, seconds=1)
    assert http.get_json(FACTS)["n"] == 2  # new filings add facts: refreshed
    assert len(seen) == 2


def test_submissions_are_never_served_from_disk(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"n": len(seen)})

    http = client(tmp_path, handler)
    assert http.get_json(SUBMISSIONS)["n"] == 1
    assert http.get_json(SUBMISSIONS)["n"] == 2
    assert not list(tmp_path.rglob("*.body"))


def test_a_failed_fetch_is_not_cached(tmp_path: Path) -> None:
    answers = [httpx.Response(404), httpx.Response(200, content=b"doc")]
    http = client(tmp_path, lambda request: answers.pop(0))
    with pytest.raises(httpx.HTTPStatusError):
        http.get_bytes(DOC)
    assert http.get_bytes(DOC) == b"doc"


def test_the_user_agent_is_not_written_to_the_cache(tmp_path: Path) -> None:
    http = client(tmp_path, lambda request: httpx.Response(200, content=b"doc"))
    http.get_bytes(DOC)
    stored = b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
    assert b"x@example.test" not in stored


def test_without_a_cache_every_call_goes_to_the_sec() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"doc")

    http = SecHttpClient(
        app_name="App", contact_email="x@example.test", transport=httpx.MockTransport(handler)
    )
    http.get_bytes(DOC)
    http.get_bytes(DOC)
    assert len(seen) == 2


def test_the_provider_returns_the_raw_filing_and_its_url(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"raw 10-K")

    provider = SecEdgarProvider(
        app_name="App",
        contact_email="x@example.test",
        transport=httpx.MockTransport(handler),
        cache=FileResponseCache(tmp_path),
    )
    url, body = provider.get_filing_document(320193, "0000320193-25-000079", "aapl-20250927.htm")
    assert url == DOC and body == b"raw 10-K"
    assert provider.get_filing_document(320193, "0000320193-25-000079", "aapl-20250927.htm") == (
        url,
        b"raw 10-K",
    )
    assert len(seen) == 1 and seen[0].headers["user-agent"] == "App x@example.test"


def test_a_failed_write_leaves_no_temporary_file_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    def broken_replace(src: object, dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(OSError, match="disk full"):
        FileResponseCache(tmp_path).put(DOC, b"body")
    assert not list(tmp_path.rglob("*.tmp"))


def test_delete_removes_both_files(tmp_path: Path) -> None:
    cache = FileResponseCache(tmp_path)
    cache.put(DOC, b"x")
    cache.delete(DOC)
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


def test_a_cached_document_keeps_its_declared_charset(tmp_path: Path) -> None:
    body = "café".encode("latin-1")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=body, headers={"content-type": "text/html; charset=ISO-8859-1"}
        )

    http = client(tmp_path, handler)
    assert http.get_text(DOC) == "café"  # fetched
    assert http.get_text(DOC) == "café"  # read back from disk
