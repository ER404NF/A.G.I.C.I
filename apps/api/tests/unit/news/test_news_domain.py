"""M9 news identity, time and availability rules (M9.13-M9.16)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from trading_platform.news.domain.availability import (
    AvailabilityQuality,
    LeakageError,
    assert_no_lookahead,
    availability_for,
    labelled,
)
from trading_platform.news.domain.identity import (
    KnownItem,
    SameItem,
    content_hash,
    normalize_title,
    payload_hash,
    resolve_item,
    title_hash,
)
from trading_platform.news.domain.timestamps import (
    PARSER_VERSION,
    TimeConfidence,
    normalize_timestamp,
)
from trading_platform.news.domain.urls import UnsafeUrlError, canonicalize_url

OBSERVED = datetime(2026, 9, 18, 12, 0, tzinfo=UTC)


# -- M9.13: time -----------------------------------------------------------------------------
class TestTimestamps:
    def test_an_explicit_offset_is_exact_and_the_original_is_kept(self) -> None:
        result = normalize_timestamp("2026-09-18T15:30:00+03:00")
        assert result.utc == datetime(2026, 9, 18, 12, 30, tzinfo=UTC)
        assert result.confidence is TimeConfidence.EXPLICIT_OFFSET
        assert result.original == "2026-09-18T15:30:00+03:00"
        assert result.parser_version == PARSER_VERSION and result.declared_timezone is None

    @pytest.mark.parametrize(
        "text",
        [
            "2026-09-18T12:30:00Z",
            "20260918T123000Z",  # GDELT's compact form
            "Fri, 18 Sep 2026 12:30:00 GMT",
            "Fri, 18 Sep 2026 12:30:00 +0000",
            "Fri, 18 Sep 2026 12:30:00 -0000",  # RFC 2822: UTC, writer's zone unknown
            "Fri, 18 Sep 2026 08:30:00 EDT",  # an RFC 822 zone
            "Fri, 18 Sep 2026 15:30:00 +0300",
        ],
    )
    def test_the_common_feed_formats_agree_on_the_same_moment(self, text: str) -> None:
        result = normalize_timestamp(text)
        assert result.utc == datetime(2026, 9, 18, 12, 30, tzinfo=UTC), text
        assert result.confidence is TimeConfidence.EXPLICIT_OFFSET

    def test_a_bare_local_time_is_never_silently_taken_for_utc(self) -> None:
        result = normalize_timestamp("2026-09-18 15:30:00")
        assert result.utc is None
        assert result.confidence is TimeConfidence.UNKNOWN_ZONE
        assert "NO_TIME_ZONE" in result.flags and result.original == "2026-09-18 15:30:00"

    def test_a_bare_rfc822_time_is_never_silently_taken_for_utc(self) -> None:
        # the standard library reports offset 0 (not None) for an RFC 822 text with no zone at all
        result = normalize_timestamp("Fri, 18 Sep 2026 15:30:00")
        assert result.utc is None
        assert result.confidence is TimeConfidence.UNKNOWN_ZONE
        assert "NO_TIME_ZONE" in result.flags

    def test_a_declared_source_zone_converts_a_bare_rfc822_time(self) -> None:
        result = normalize_timestamp(
            "Fri, 18 Sep 2026 15:30:00", declared_timezone="Europe/Istanbul"
        )
        assert result.utc == datetime(2026, 9, 18, 12, 30, tzinfo=UTC)
        assert result.confidence is TimeConfidence.DECLARED_ZONE

    @pytest.mark.parametrize("zone", ["TRT", "CEST", "XYZ", "PM"])
    def test_a_zone_word_that_is_not_an_rfc822_name_is_not_read_as_utc(self, zone: str) -> None:
        text = f"Fri, 18 Sep 2026 15:30:00 {zone}"
        for declared in (None, "Europe/Istanbul"):
            result = normalize_timestamp(text, declared_timezone=declared)
            assert result.utc is None, (text, declared)
            assert result.confidence is TimeConfidence.UNPARSEABLE
            assert result.original == text

    @pytest.mark.parametrize(
        ("text", "zone"),
        [
            ("9999-12-31T23:59:59-05:00", None),  # the UTC instant is past year 9999
            ("0001-01-01T00:00:00+05:00", None),  # ... and before year 1
            ("9999-12-31T23:59:59", "America/New_York"),
            ("0001-01-01T00:00:00", "Asia/Tokyo"),
            ("Fri, 31 Dec 9999 23:59:59 -0500", None),
        ],
    )
    def test_a_time_outside_the_years_a_datetime_holds_is_unparseable_not_a_crash(
        self, text: str, zone: str | None
    ) -> None:
        result = normalize_timestamp(text, declared_timezone=zone)
        assert result.utc is None and result.confidence is TimeConfidence.UNPARSEABLE
        assert result.flags == ("UNPARSEABLE", "OUT_OF_RANGE")
        assert result.original == text

    def test_an_offset_glued_to_the_seconds_is_still_read(self) -> None:
        result = normalize_timestamp("Fri, 18 Sep 2026 15:30:00+0300")
        assert result.utc == datetime(2026, 9, 18, 12, 30, tzinfo=UTC)
        assert result.confidence is TimeConfidence.EXPLICIT_OFFSET

    def test_a_declared_source_zone_converts_a_bare_time_and_says_so(self) -> None:
        result = normalize_timestamp("2026-09-18T15:30:00", declared_timezone="Europe/Istanbul")
        assert result.utc == datetime(2026, 9, 18, 12, 30, tzinfo=UTC)
        assert result.confidence is TimeConfidence.DECLARED_ZONE
        assert result.declared_timezone == "Europe/Istanbul"

    def test_an_explicit_offset_beats_the_declared_zone(self) -> None:
        result = normalize_timestamp("2026-09-18T12:30:00Z", declared_timezone="Europe/Istanbul")
        assert result.utc == datetime(2026, 9, 18, 12, 30, tzinfo=UTC)
        assert result.confidence is TimeConfidence.EXPLICIT_OFFSET

    def test_daylight_saving_oddities_are_flagged_not_hidden(self) -> None:
        autumn = normalize_timestamp("2026-11-01T01:30:00", declared_timezone="America/New_York")
        assert "AMBIGUOUS_LOCAL_TIME" in autumn.flags  # the clock showed 01:30 twice
        spring = normalize_timestamp("2026-03-08T02:30:00", declared_timezone="America/New_York")
        assert "NONEXISTENT_LOCAL_TIME" in spring.flags  # the clock skipped it
        ordinary = normalize_timestamp("2026-06-01T12:00:00", declared_timezone="America/New_York")
        assert ordinary.flags == ()

    @pytest.mark.parametrize(
        "text", [None, "", "   ", "yesterday", "32 Sep 2026", "2026-13-45T00:00:00Z"]
    )
    def test_garbage_is_unparseable_and_keeps_its_original_text(self, text: str | None) -> None:
        result = normalize_timestamp(text)
        assert result.utc is None and result.confidence is TimeConfidence.UNPARSEABLE
        assert result.original == (text or "")

    def test_implausible_and_future_times_are_flagged(self) -> None:
        assert "IMPLAUSIBLY_OLD" in normalize_timestamp("1970-01-01T00:00:00Z").flags
        future = normalize_timestamp("2026-09-18T12:10:00Z", observed_at=OBSERVED)
        assert "FUTURE_TIMESTAMP" in future.flags
        within_skew = normalize_timestamp("2026-09-18T12:03:00Z", observed_at=OBSERVED)
        assert within_skew.flags == ()

    def test_a_mistyped_source_zone_is_a_configuration_error_not_data(self) -> None:
        with pytest.raises(ValueError, match="unknown time zone"):
            normalize_timestamp("2026-09-18T12:30:00", declared_timezone="Mars/Olympus")
        with pytest.raises(ValueError, match="timezone-aware"):
            normalize_timestamp("2026-09-18T12:30:00Z", observed_at=datetime(2026, 9, 18))


# -- M9.15: URLs -----------------------------------------------------------------------------
class TestUrls:
    def test_case_default_ports_fragments_and_order_are_normalized(self) -> None:
        a = canonicalize_url("HTTPS://News.Example.COM:443/a/b?b=2&a=1#section")
        b = canonicalize_url("https://news.example.com/a/b?a=1&b=2")
        assert a.url == b.url == "https://news.example.com/a/b?a=1&b=2"
        assert a.sha256 == b.sha256

    def test_only_known_tracking_parameters_are_removed(self) -> None:
        result = canonicalize_url(
            "https://x.example/p?id=42&utm_source=tw&UTM_Medium=x&fbclid=abc&page=2&gclid=z"
        )
        assert result.url == "https://x.example/p?id=42&page=2"
        assert "TRACKING_PARAMS_REMOVED" in result.flags

    def test_a_functional_parameter_is_never_removed(self) -> None:
        # `ref`, `source`, `id`, `article` and `v` can all name which page this is
        url = "https://x.example/watch?article=7&id=3&ref=home&source=wire&v=9"
        result = canonicalize_url(url)
        assert result.url == url and result.flags == ()

    def test_the_path_is_left_alone_but_an_empty_one_becomes_a_slash(self) -> None:
        assert canonicalize_url("https://x.example/a/").url == "https://x.example/a/"
        assert canonicalize_url("https://x.example/a").url == "https://x.example/a"
        assert canonicalize_url("https://x.example").url == "https://x.example/"

    def test_a_non_default_port_and_an_international_host_survive_correctly(self) -> None:
        assert canonicalize_url("http://x.example:8080/a").url == "http://x.example:8080/a"
        assert canonicalize_url("https://bücher.example/a").url == "https://xn--bcher-kva.example/a"

    def test_credentials_are_removed_and_flagged(self) -> None:
        result = canonicalize_url("https://user:secret@x.example/a")
        assert result.url == "https://x.example/a" and "CREDENTIALS_REMOVED" in result.flags
        assert "secret" not in result.url

    @pytest.mark.parametrize(
        "bad",
        [
            "javascript:alert(1)",
            "data:text/html,<script>1</script>",
            "file:///etc/passwd",
            "ftp://x.example/a",
            "//x.example/a",
            "/relative/path",
            "https://",
            "https://x.example:notaport/a",
            "https://x.example/a\nb",
            "",
            "https://x.example/" + "a" * 3000,
        ],
    )
    def test_anything_but_a_plain_http_url_is_refused(self, bad: str) -> None:
        with pytest.raises(UnsafeUrlError):
            canonicalize_url(bad)


# -- M9.15: exact identity ------------------------------------------------------------------
class TestIdentity:
    def test_titles_differing_only_in_case_spacing_and_edge_punctuation_hash_alike(self) -> None:
        a = title_hash("  Fed Holds Rates Steady — ")
        b = title_hash("FED HOLDS   RATES STEADY")
        c = title_hash("“Fed holds rates steady.”")
        assert a == b == c

    def test_a_different_word_is_a_different_headline(self) -> None:
        assert title_hash("Fed holds rates") != title_hash("Fed cuts rates")
        assert (
            normalize_title("Ｆｅｄ　ｈｏｌｄｓ") == "fed holds"
        )  # full-width letters fold to ASCII

    def test_a_revision_compares_title_and_summary_and_nothing_else(self) -> None:
        base = content_hash("Fed holds rates", "Officials left the range unchanged.")
        assert base == content_hash("Fed holds rates ", " Officials left the  range unchanged.")
        assert base != content_hash("Fed holds rates", "Officials left the range unchanged, 9-2.")
        assert base != content_hash("Fed holds rates today", "Officials left the range unchanged.")
        assert content_hash("a b", "") != content_hash("a", "b")  # the parts cannot run together

    def test_the_payload_hash_is_the_hash_of_the_bytes(self) -> None:
        assert payload_hash(b"abc") == (
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        )

    def test_the_publishers_own_item_id_identifies_the_item(self) -> None:
        known = [KnownItem("n1", "fed", "A-1", "https://x.example/a")]
        result = resolve_item("fed", "A-1", "https://x.example/changed-url", known)
        assert (result.verdict, result.news_id) == (SameItem.BY_SOURCE_ITEM_ID, "n1")

    def test_the_same_url_identifies_an_item_that_has_no_id_of_its_own(self) -> None:
        known = [KnownItem("n1", "rss", None, "https://x.example/a")]
        result = resolve_item("rss", None, "https://x.example/a", known)
        assert (result.verdict, result.news_id) == (SameItem.BY_CANONICAL_URL, "n1")

    def test_different_ids_at_one_url_are_different_items(self) -> None:
        known = [KnownItem("n1", "wire", "post-1", "https://x.example/live")]
        result = resolve_item("wire", "post-2", "https://x.example/live", known)
        assert result.verdict is SameItem.NEW  # a live blog reuses its page: never merged

    def test_another_sources_item_is_never_this_item(self) -> None:
        known = [KnownItem("n1", "reuters", "A-1", "https://x.example/a")]
        same_everything = resolve_item("ap", "A-1", "https://x.example/a", known)
        assert (
            same_everything.verdict is SameItem.NEW
        )  # syndication is event evidence, not identity

    def test_an_ambiguous_url_is_not_merged_without_an_id(self) -> None:
        known = [
            KnownItem("n1", "rss", None, "https://x.example/a"),
            KnownItem("n2", "rss", None, "https://x.example/a"),
        ]
        result = resolve_item("rss", None, "https://x.example/a", known)
        assert result.verdict is SameItem.NEW and result.news_id is None

    def test_nothing_known_is_new(self) -> None:
        assert resolve_item("rss", "x", "https://x.example/a", []).verdict is SameItem.NEW


# -- M9.14: availability and look-ahead ---------------------------------------------------------
class TestAvailability:
    def test_live_news_is_available_when_we_first_saw_it_not_when_it_says_it_was_published(
        self,
    ) -> None:
        availability = availability_for(first_observed_at=OBSERVED)
        assert availability.available_at == OBSERVED
        assert availability.quality is AvailabilityQuality.LIVE

    def test_a_historical_import_is_labelled_reconstructed(self) -> None:
        earlier = OBSERVED - timedelta(days=400)
        availability = availability_for(first_observed_at=OBSERVED, reconstructed_at=earlier)
        assert availability.available_at == earlier
        assert availability.quality is AvailabilityQuality.RECONSTRUCTED

    def test_a_dataset_is_reconstructed_as_soon_as_one_input_is(self) -> None:
        live = availability_for(first_observed_at=OBSERVED)
        old = availability_for(first_observed_at=OBSERVED, reconstructed_at=OBSERVED)
        assert labelled([live, live]) is AvailabilityQuality.LIVE
        assert labelled([live, old]) is AvailabilityQuality.RECONSTRUCTED

    def test_an_input_available_after_the_decision_fails_the_build(self) -> None:
        decision = OBSERVED
        assert_no_lookahead([("a", decision), ("b", decision - timedelta(seconds=1))], decision)
        with pytest.raises(LeakageError, match="1 input") as raised:
            assert_no_lookahead(
                [
                    ("early", decision - timedelta(hours=1)),
                    ("late", decision + timedelta(seconds=1)),
                ],
                decision,
            )
        assert "late" in str(raised.value) and "early" not in str(raised.value)

    def test_the_failure_names_every_late_input_and_caps_the_list(self) -> None:
        late = [(f"item-{i}", OBSERVED + timedelta(minutes=i + 1)) for i in range(8)]
        with pytest.raises(LeakageError, match="8 input") as raised:
            assert_no_lookahead(late, OBSERVED)
        assert "and 3 more" in str(raised.value)

    def test_naive_times_are_refused_not_assumed(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            assert_no_lookahead([("a", datetime(2026, 1, 1))], OBSERVED)
        with pytest.raises(ValueError, match="timezone-aware"):
            availability_for(first_observed_at=datetime(2026, 1, 1))
