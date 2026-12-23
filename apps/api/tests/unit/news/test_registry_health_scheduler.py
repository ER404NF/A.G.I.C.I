"""The news source registry file, the health rules and the scheduling rules (M9.37, M9.38)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from pydantic import ValidationError

from trading_platform.news.health import (
    FeedState,
    SourceHealth,
    evaluate_health,
)
from trading_platform.news.models import SourceCursor
from trading_platform.news.registry import NewsConfig, load_news_config
from trading_platform.news.scheduler import FeedPlan, is_due, order_plans, plans

REPO = Path(__file__).resolve().parents[5]
NOW = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)


def config_with(**source_over: object) -> dict:  # type: ignore[type-arg]
    source = {
        "source_id": "fed_press",
        "display_name": "Fed press",
        "authority_class": "PRIMARY_CENTRAL_BANK",
        "feeds": [{"url": "https://www.federalreserve.gov/feeds/press_all.xml"}],
        **source_over,
    }
    return {"version": 1, "user_agent": "agici-research/0.1 (test)", "sources": [source]}


# -- the real config file ----------------------------------------------------------------------
def test_the_shipped_config_is_valid_and_every_payload_policy_has_its_basis() -> None:
    config = load_news_config(REPO / "config" / "news_sources.yaml")
    assert {s.source_id for s in config.sources} >= {"fed_press", "ecb_press", "bls_releases"}
    for source in config.sources:
        assert source.authority_class.startswith("PRIMARY_")
        if source.copyright_policy == "STORE_PAYLOAD":
            assert source.terms_note and len(source.terms_note) > 20
        for feed in source.feeds:
            assert feed.url.startswith("https://") and feed.poll_interval_seconds >= 60
    # only what its own terms clearly allow is polled (docs/release/data-source-terms.md)
    assert {s.source_id for s in config.enabled_sources()} == {
        "fed_press",
        "fed_speeches",
        "ecb_press",
    }
    assert config.allowed_hosts() == {"www.federalreserve.gov", "www.ecb.europa.eu"}
    assert "@" not in config.user_agent  # no personal contact address is sent to anyone


def test_the_shipped_config_does_not_stub_sources_it_cannot_justify() -> None:
    ids = {s.source_id for s in load_news_config(REPO / "config" / "news_sources.yaml").sources}
    assert not {i for i in ids if "sec" in i or "kap" in i or "gdelt" in i}


# -- validation --------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("override", "why"),
    [
        ({"authority_class": "TRUSTED_BLOG"}, "authority_class"),
        ({"copyright_policy": "COPY_EVERYTHING"}, "copyright_policy"),
        ({"copyright_policy": "STORE_PAYLOAD"}, "terms_note"),
        ({"copyright_policy": "STORE_PAYLOAD", "terms_note": "  "}, "terms_note"),
        ({"declared_timezone": "Mars/Olympus"}, "time zone"),
        ({"source_id": "Fed Press"}, "source_id"),
        ({"feeds": []}, "feeds"),
        ({"feeds": [{"url": "http://www.federalreserve.gov/feed.xml"}]}, "https"),
        ({"feeds": [{"url": "https://user:pw@www.federalreserve.gov/feed.xml"}]}, "credentials"),
        ({"feeds": [{"url": "https://x.example/f", "poll_interval_seconds": 5}]}, "once a minute"),
        ({"feeds": [{"url": "https://x.example/f"}, {"url": "https://x.example/f"}]}, "twice"),
        ({"unexpected_key": 1}, "unexpected_key"),
    ],
)
def test_a_bad_registry_entry_is_an_error_not_a_shrug(override: dict, why: str) -> None:  # type: ignore[type-arg]
    with pytest.raises(ValidationError, match=why):
        NewsConfig.model_validate(config_with(**override))


def test_duplicate_sources_and_unknown_versions_are_refused() -> None:
    doubled = config_with()
    doubled["sources"] = doubled["sources"] * 2
    with pytest.raises(ValidationError, match="listed twice"):
        NewsConfig.model_validate(doubled)
    wrong = config_with()
    wrong["version"] = 2
    with pytest.raises(ValidationError, match="unsupported"):
        NewsConfig.model_validate(wrong)


def test_a_missing_or_broken_file_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="cannot read"):
        load_news_config(tmp_path / "missing.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("sources: [unclosed", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid YAML"):
        load_news_config(bad)
    scalar = tmp_path / "scalar.yaml"
    scalar.write_text("just text", encoding="utf-8")
    with pytest.raises(ValueError, match="mapping"):
        load_news_config(scalar)
    ok = tmp_path / "ok.yaml"
    ok.write_text(yaml.safe_dump(config_with()), encoding="utf-8")
    assert load_news_config(ok).sources[0].source_id == "fed_press"


def test_a_disabled_source_contributes_no_hosts_and_no_polling() -> None:
    config = NewsConfig.model_validate(config_with(enabled=False))
    assert config.allowed_hosts() == set() and plans(config) == []


# -- health ------------------------------------------------------------------------------------
def state(**over: object) -> FeedState:
    values: dict[str, object] = {
        "enabled": True,
        "poll_interval_seconds": 600,
        "last_success_at": NOW - timedelta(minutes=5),
        "last_attempt_at": NOW - timedelta(minutes=5),
        "last_new_item_at": NOW - timedelta(days=2),
        "consecutive_failures": 0,
        "last_http_status": 200,
        "last_outcome": "OK",
    }
    values.update(over)
    return FeedState(**values)  # type: ignore[arg-type]


class TestHealth:
    def test_a_polled_feed_is_healthy_even_when_it_has_published_nothing_for_days(self) -> None:
        # "a quiet weekend feed is not automatically broken": silence is not sickness
        report = evaluate_health(state(last_new_item_at=NOW - timedelta(days=9)), NOW)
        assert report.state is SourceHealth.HEALTHY

    def test_a_not_modified_answer_is_a_healthy_poll(self) -> None:
        assert evaluate_health(
            state(last_outcome="NOT_MODIFIED", last_http_status=304), NOW
        ).state is (SourceHealth.HEALTHY)

    def test_a_switched_off_source_is_disabled_whatever_else_is_true(self) -> None:
        assert evaluate_health(state(enabled=False, consecutive_failures=9), NOW).state is (
            SourceHealth.DISABLED
        )

    @pytest.mark.parametrize(
        ("status", "outcome", "expected"),
        [
            (403, "FETCH_FAILED", SourceHealth.AUTH_ERROR),
            (401, "FETCH_FAILED", SourceHealth.AUTH_ERROR),
            (429, "FETCH_FAILED", SourceHealth.RATE_LIMITED),
            (200, "PARSE_FAILED", SourceHealth.PARSER_BROKEN),
            (503, "FETCH_FAILED", SourceHealth.DEGRADED),
            (None, "FETCH_FAILED", SourceHealth.DEGRADED),
        ],
    )
    def test_each_kind_of_failure_has_its_own_state(
        self, status: int | None, outcome: str, expected: SourceHealth
    ) -> None:
        report = evaluate_health(
            state(consecutive_failures=2, last_http_status=status, last_outcome=outcome), NOW
        )
        assert report.state is expected and report.reason

    def test_no_successful_poll_for_several_intervals_is_stale(self) -> None:
        old = NOW - timedelta(hours=5)
        assert evaluate_health(state(last_success_at=old), NOW).state is SourceHealth.STALE
        recent = NOW - timedelta(minutes=40)  # under three intervals and under the floor
        assert evaluate_health(state(last_success_at=recent), NOW).state is SourceHealth.HEALTHY

    def test_the_stale_limit_scales_with_the_interval_and_has_a_floor(self) -> None:
        slow = state(poll_interval_seconds=7200, last_success_at=NOW - timedelta(hours=5))
        assert evaluate_health(slow, NOW).state is SourceHealth.HEALTHY  # under 3 x 2h
        fast = state(poll_interval_seconds=60, last_success_at=NOW - timedelta(minutes=50))
        assert evaluate_health(fast, NOW).state is SourceHealth.HEALTHY  # under the 1h floor

    def test_a_feed_never_polled_successfully_is_stale_not_healthy(self) -> None:
        report = evaluate_health(
            state(last_success_at=None, last_attempt_at=None, last_outcome=None), NOW
        )
        assert report.state is SourceHealth.STALE and "never" in report.reason

    def test_a_naive_clock_is_refused(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            evaluate_health(state(), datetime(2026, 10, 19, 12, 0))


# -- scheduling --------------------------------------------------------------------------------
def plan(source_id: str, authority: str, url: str, interval: int = 600) -> FeedPlan:
    config = NewsConfig.model_validate(
        {
            "version": 1,
            "user_agent": "agici-research/0.1 (test)",
            "sources": [
                {
                    "source_id": source_id,
                    "display_name": source_id,
                    "authority_class": authority,
                    "feeds": [{"url": url, "poll_interval_seconds": interval}],
                }
            ],
        }
    )
    return plans(config)[0]


def cursor(last_attempt: datetime | None) -> SimpleNamespace:
    return SimpleNamespace(last_attempt_at=last_attempt)


class TestScheduling:
    def test_a_feed_never_attempted_is_due(self) -> None:
        p = plan("alpha", "PRIMARY_CENTRAL_BANK", "https://a.example/f")
        assert is_due(p, None, NOW) and is_due(p, cursor(None), NOW)  # type: ignore[arg-type]

    def test_a_feed_is_due_one_interval_after_its_last_attempt_and_not_before(self) -> None:
        p = plan("alpha", "PRIMARY_CENTRAL_BANK", "https://a.example/f", interval=600)
        assert not is_due(p, cursor(NOW - timedelta(seconds=599)), NOW)  # type: ignore[arg-type]
        assert is_due(p, cursor(NOW - timedelta(seconds=600)), NOW)  # type: ignore[arg-type]

    def test_official_sources_come_before_publishers_then_the_longest_waiting(self) -> None:
        publisher = plan("paper", "NEWS_PUBLISHER", "https://p.example/f")
        stats = plan("stats", "PRIMARY_STATISTICS", "https://s.example/f")
        bank_old = plan("bank_old", "PRIMARY_CENTRAL_BANK", "https://b.example/old")
        bank_new = plan("bank_new", "PRIMARY_CENTRAL_BANK", "https://b.example/new")
        bank_never = plan("bank_never", "PRIMARY_CENTRAL_BANK", "https://b.example/never")
        ordered = order_plans(
            [
                (publisher, cursor(NOW - timedelta(days=1))),  # type: ignore[list-item]
                (stats, cursor(NOW - timedelta(hours=2))),  # type: ignore[list-item]
                (bank_new, cursor(NOW - timedelta(minutes=11))),  # type: ignore[list-item]
                (bank_old, cursor(NOW - timedelta(hours=3))),  # type: ignore[list-item]
                (bank_never, None),
            ]
        )
        assert [p.source.source_id for p, _ in ordered] == [
            "bank_never",  # never polled counts as waiting longest
            "bank_old",
            "bank_new",
            "stats",
            "paper",
        ]


def test_an_attempt_dated_in_the_future_does_not_silence_a_feed() -> None:
    [plan] = plans(NewsConfig.model_validate(config_with()))
    now = datetime(2026, 9, 18, 12, 0, tzinfo=UTC)
    cursor = SourceCursor(last_attempt_at=now + timedelta(days=365))
    assert is_due(plan, cursor, now)
