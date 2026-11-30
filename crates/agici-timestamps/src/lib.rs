//! Publisher-timestamp normalization (M9.13): a Rust port of `news/domain/timestamps.py`.
//!
//! A publisher's timestamp is a claim, and often a sloppy one. This turns the text into a UTC moment
//! when the text says enough to do so, and otherwise says so plainly:
//!
//! * an explicit offset (`Z`, `+0300`, an RFC 822 zone such as `GMT` or `EST`) is exact;
//! * no offset, but the source declares its zone: converted, and marked as declared;
//! * no offset and no declared zone: no UTC value, nothing assumed.
//!
//! **This is a partial port, by design.** [`normalize`] answers only for the shapes in [`iso`] and
//! [`rfc822`] and for values `datetime` would accept; for anything else it returns `None`, meaning
//! "not mine", and the Python reference decides. It never guesses, so the Rust path can only ever
//! agree with Python or step aside. The differential tests in `apps/api/tests/differential` hold it
//! to that. (The "unparseable" and "out of range" outcomes are deliberately left to the reference too.)
#![forbid(unsafe_code)]

mod calendar;
mod iso;
mod rfc822;

use calendar::{
    EARLIEST_PLAUSIBLE_MICROS, Local, MAX_UTC_MICROS, MICROS_PER_SECOND, MIN_UTC_MICROS,
};
use jiff::civil::DateTime;
use jiff::tz::{AmbiguousOffset, TimeZone};

/// A publisher's clock may run a little ahead of ours; more than this is flagged, not trusted.
const FUTURE_TOLERANCE_MICROS: i64 = 5 * 60 * MICROS_PER_SECOND;

/// A text read into wall-clock fields, with its own offset (seconds east of UTC) when it gave one.
pub(crate) struct Parsed {
    pub local: Local,
    pub offset_seconds: Option<i64>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Confidence {
    /// The text carries its own offset.
    ExplicitOffset,
    /// The source's configured zone, applied to a bare local time.
    DeclaredZone,
    /// A local time with no zone anywhere: no UTC value is produced.
    UnknownZone,
}

impl Confidence {
    /// The name the Python `TimeConfidence` enum uses.
    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::ExplicitOffset => "EXPLICIT_OFFSET",
            Self::DeclaredZone => "DECLARED_ZONE",
            Self::UnknownZone => "UNKNOWN_ZONE",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Normalized {
    /// Microseconds since the epoch, or `None` when the text gave no zone and none was declared.
    pub utc_micros: Option<i64>,
    pub confidence: Confidence,
    /// In the order the Python reference appends them.
    pub flags: Vec<&'static str>,
}

/// A bare wall-clock time in a named zone, with the daylight-saving oddity named, not hidden.
/// `None` if the zone is unknown here or the instant is out of range: the caller falls back.
fn local_in_zone(local: &Local, name: &str) -> Option<(i64, Option<&'static str>)> {
    let zone = TimeZone::get(name).ok()?;
    let civil = DateTime::new(
        i16::try_from(local.year).ok()?,
        i8::try_from(local.month).ok()?,
        i8::try_from(local.day).ok()?,
        i8::try_from(local.hour).ok()?,
        i8::try_from(local.minute).ok()?,
        i8::try_from(local.second).ok()?,
        i32::try_from(local.micro * 1000).ok()?,
    )
    .ok()?;
    let ambiguous = zone.to_ambiguous_timestamp(civil);
    let flag = match ambiguous.offset() {
        AmbiguousOffset::Unambiguous { .. } => None,
        // the clock skipped this time (spring) ...
        AmbiguousOffset::Gap { .. } => Some("NONEXISTENT_LOCAL_TIME"),
        // ... or showed it twice (autumn)
        AmbiguousOffset::Fold { .. } => Some("AMBIGUOUS_LOCAL_TIME"),
    };
    // "compatible": the offset in force before the transition, as Python's `fold=0` reads it
    let instant = ambiguous.compatible().ok()?;
    Some((instant.as_microsecond(), flag))
}

/// Normalize one publisher timestamp, or return `None` when the text is not one this port handles.
///
/// `text` must already be stripped of surrounding whitespace the way Python's `str.strip` does it.
/// `observed_at_micros` is when we saw the item, used only to flag a time from the future.
#[must_use]
pub fn normalize(
    text: &str,
    declared_timezone: Option<&str>,
    observed_at_micros: Option<i64>,
) -> Option<Normalized> {
    if text.is_empty() || text.trim() != text {
        return None;
    }
    let parsed = iso::parse(text).or_else(|| rfc822::parse(text))?;

    let (utc, confidence, mut flags) = match (parsed.offset_seconds, declared_timezone) {
        (Some(offset), _) => {
            let utc = parsed
                .local
                .epoch_micros()
                .checked_sub(offset * MICROS_PER_SECOND)?;
            (utc, Confidence::ExplicitOffset, Vec::new())
        }
        (None, Some(name)) => {
            let (utc, flag) = local_in_zone(&parsed.local, name)?;
            (utc, Confidence::DeclaredZone, flag.into_iter().collect())
        }
        (None, None) => {
            return Some(Normalized {
                utc_micros: None,
                confidence: Confidence::UnknownZone,
                flags: vec!["NO_TIME_ZONE"],
            });
        }
    };
    if !(MIN_UTC_MICROS..=MAX_UTC_MICROS).contains(&utc) {
        return None; // the reference reports these as OUT_OF_RANGE
    }

    if utc < EARLIEST_PLAUSIBLE_MICROS {
        flags.push("IMPLAUSIBLY_OLD");
    }
    if let Some(observed) = observed_at_micros
        && utc > observed.checked_add(FUTURE_TOLERANCE_MICROS)?
    {
        flags.push("FUTURE_TIMESTAMP");
    }
    Some(Normalized {
        utc_micros: Some(utc),
        confidence,
        flags,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Microseconds since the epoch of a UTC wall-clock time.
    fn at(year: i64, month: i64, day: i64, hour: i64, minute: i64, second: i64) -> i64 {
        Local {
            year,
            month,
            day,
            hour,
            minute,
            second,
            micro: 0,
        }
        .epoch_micros()
    }

    fn run(text: &str, zone: Option<&str>) -> Normalized {
        normalize(text, zone, None).unwrap_or_else(|| panic!("{text:?} should be handled"))
    }

    #[test]
    fn the_common_feed_formats_agree_on_the_same_moment() {
        let expected = at(2026, 9, 18, 12, 30, 0);
        for text in [
            "2026-09-18T12:30:00Z",
            "20260918T123000Z",
            "2026-09-18T15:30:00+03:00",
            "2026-09-18T15:30:00+0300",
            "2026-09-18T15:30+03",
            "Fri, 18 Sep 2026 12:30:00 GMT",
            "Fri, 18 Sep 2026 12:30:00 +0000",
            "Fri, 18 Sep 2026 12:30:00 -0000",
            "Fri, 18 Sep 2026 08:30:00 EDT",
            "Fri, 18 Sep 2026 15:30:00 +0300",
            "18 Sep 2026 12:30 UT",
        ] {
            let got = run(text, None);
            assert_eq!(got.utc_micros, Some(expected), "{text}");
            assert_eq!(got.confidence, Confidence::ExplicitOffset, "{text}");
            assert!(got.flags.is_empty(), "{text}");
        }
    }

    #[test]
    fn a_bare_time_is_never_taken_for_utc() {
        for text in [
            "2026-09-18 15:30:00",
            "Fri, 18 Sep 2026 15:30:00",
            "2026-09-18",
        ] {
            let got = run(text, None);
            assert_eq!(got.utc_micros, None, "{text}");
            assert_eq!(got.confidence, Confidence::UnknownZone, "{text}");
            assert_eq!(got.flags, ["NO_TIME_ZONE"], "{text}");
        }
    }

    #[test]
    fn a_declared_zone_converts_a_bare_time() {
        let expected = at(2026, 9, 18, 12, 30, 0);
        for text in ["2026-09-18T15:30:00", "Fri, 18 Sep 2026 15:30:00"] {
            let got = run(text, Some("Europe/Istanbul"));
            assert_eq!(got.utc_micros, Some(expected), "{text}");
            assert_eq!(got.confidence, Confidence::DeclaredZone, "{text}");
        }
    }

    #[test]
    fn an_explicit_offset_beats_the_declared_zone() {
        let got = run("2026-09-18T12:30:00Z", Some("Europe/Istanbul"));
        assert_eq!(got.utc_micros, Some(at(2026, 9, 18, 12, 30, 0)));
        assert_eq!(got.confidence, Confidence::ExplicitOffset);
    }

    #[test]
    fn daylight_saving_oddities_are_flagged_not_hidden() {
        // spring: 02:30 does not exist; the offset in force before the gap (-05:00) is used
        let spring = run("2026-03-08T02:30:00", Some("America/New_York"));
        assert_eq!(spring.flags, ["NONEXISTENT_LOCAL_TIME"]);
        assert_eq!(spring.utc_micros, Some(at(2026, 3, 8, 7, 30, 0)));
        // autumn: 01:30 happens twice; the first one (-04:00) is used
        let autumn = run("2026-11-01T01:30:00", Some("America/New_York"));
        assert_eq!(autumn.flags, ["AMBIGUOUS_LOCAL_TIME"]);
        assert_eq!(autumn.utc_micros, Some(at(2026, 11, 1, 5, 30, 0)));
        let ordinary = run("2026-06-01T12:00:00", Some("America/New_York"));
        assert!(ordinary.flags.is_empty());
    }

    #[test]
    fn a_fraction_is_truncated_never_rounded() {
        let got = run("2026-09-18T12:30:00.1234567Z", None);
        assert_eq!(got.utc_micros, Some(at(2026, 9, 18, 12, 30, 0) + 123_456));
        let got = run("2026-09-18T12:30:00.5Z", None);
        assert_eq!(got.utc_micros, Some(at(2026, 9, 18, 12, 30, 0) + 500_000));
    }

    #[test]
    fn the_old_and_the_future_are_flagged() {
        let old = run("1970-01-01T00:00:00Z", None);
        assert_eq!(old.flags, ["IMPLAUSIBLY_OLD"]);
        let observed = at(2026, 9, 18, 12, 0, 0);
        let future = normalize("2026-09-18T12:10:00Z", None, Some(observed)).unwrap();
        assert_eq!(future.flags, ["FUTURE_TIMESTAMP"]);
        let within = normalize("2026-09-18T12:03:00Z", None, Some(observed)).unwrap();
        assert!(within.flags.is_empty());
    }

    #[test]
    fn what_it_does_not_handle_it_leaves_to_the_reference() {
        for text in [
            "",
            "  2026-09-18T12:30:00Z",
            "yesterday",
            "2026-W38-5",                       // a week date
            "2026-09-18T24:00:00Z",             // midnight written as 24:00
            "2026-13-45T00:00:00Z",             // not a date
            "2026-09-18T12:30:00+24:00",        // an offset of a full day
            "2026-09-18T12:30:00z",             // lower-case Z
            "2026-09-18X12:30:00Z",             // an unusual separator
            "2026-09-18T12:30.5Z",              // a fraction on the minutes
            "Fri, 18 Sep 2026 12:30:00 TRT",    // a zone word RFC 822 does not define
            "Fri, 18 Sep 2026 12:30:00 +03:00", // a colon in an RFC 822 offset
            "Fri, 18 Sep 2026 12:30:00 GMT (comment)",
            "Fri, 18 Sep ٢٠٢٦ 12:30:00 GMT", // not ASCII
        ] {
            assert_eq!(normalize(text, None, None), None, "{text:?}");
        }
        // a zone this crate's database does not know
        assert_eq!(
            normalize("2026-09-18T12:30:00", Some("Mars/Olympus"), None),
            None
        );
    }

    #[test]
    fn an_instant_outside_years_1_to_9999_is_left_to_the_reference() {
        for text in ["9999-12-31T23:59:59-05:00", "0001-01-01T00:00:00+05:00"] {
            assert_eq!(normalize(text, None, None), None, "{text}");
        }
        assert_eq!(
            normalize("9999-12-31T23:59:59", Some("America/New_York"), None),
            None
        );
    }
}
