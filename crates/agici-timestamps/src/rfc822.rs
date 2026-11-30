//! The RFC 822 / 2822 date shape RSS feeds use (`Fri, 18 Sep 2026 12:30:00 GMT`), read as the
//! `email.utils.parsedate_tz` of CPython 3.13 reads it.
//!
//! `parsedate_tz` is far looser than the RFC (a comma anywhere, `dd-Mon-yy`, a month before the day,
//! a dotted time, Unicode digits, `1_0` as ten, and a zone of `0` for a text with none). None of that
//! is ported: a text outside the grammar below, or with values `datetime` would refuse, is answered
//! with `None` ("not mine"), and the Python reference decides.
//!
//! ```text
//! text := [ dayname [,] ] D Mon YYYY|YY H:M[:S] [ zone ]       (ASCII only, single-space-separated)
//! zone := (+|-)HHMM | UT | UTC | GMT | Z | AST | ADT | EST | EDT | CST | CDT | MST | MDT | PST | PDT
//! ```
//!
//! A zone word outside that list (`TRT`, `CEST`) is not read here; the reference calls it unparseable.

use crate::Parsed;
use crate::calendar::Local;

const DAY_NAMES: [&str; 7] = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];

const MONTHS: [(&str, i64); 23] = [
    ("jan", 1),
    ("feb", 2),
    ("mar", 3),
    ("apr", 4),
    ("may", 5),
    ("jun", 6),
    ("jul", 7),
    ("aug", 8),
    ("sep", 9),
    ("oct", 10),
    ("nov", 11),
    ("dec", 12),
    ("january", 1),
    ("february", 2),
    ("march", 3),
    ("april", 4),
    ("june", 6),
    ("july", 7),
    ("august", 8),
    ("september", 9),
    ("october", 10),
    ("november", 11),
    ("december", 12),
];

/// The zone names CPython's `email._parseaddr._timezones` knows, as `±HHMM` numbers.
const ZONES: [(&str, i64); 14] = [
    ("UT", 0),
    ("UTC", 0),
    ("GMT", 0),
    ("Z", 0),
    ("AST", -400),
    ("ADT", -300),
    ("EST", -500),
    ("EDT", -400),
    ("CST", -600),
    ("CDT", -500),
    ("MST", -700),
    ("MDT", -600),
    ("PST", -800),
    ("PDT", -700),
];

/// The ASCII characters Python's `str.split()` splits on.
fn is_space(c: char) -> bool {
    matches!(
        c,
        ' ' | '\t' | '\n' | '\x0b' | '\x0c' | '\r' | '\x1c'..='\x1f'
    )
}

/// A number of `min..=max` ASCII digits.
fn digits(text: &str, min: usize, max: usize) -> Option<i64> {
    if text.len() < min || text.len() > max || !text.bytes().all(|c| c.is_ascii_digit()) {
        return None;
    }
    Some(
        text.bytes()
            .fold(0, |value, c| value * 10 + i64::from(c - b'0')),
    )
}

/// `±HHMM` as parsedate_tz converts it: sign, then hours and minutes (the minutes are not limited to 59).
fn hhmm_seconds(value: i64) -> i64 {
    let magnitude = value.abs();
    let seconds = (magnitude / 100) * 3600 + (magnitude % 100) * 60;
    if value < 0 { -seconds } else { seconds }
}

fn zone_seconds(word: &str) -> Option<i64> {
    let bytes = word.as_bytes();
    if bytes.len() == 5 && matches!(bytes[0], b'+' | b'-') {
        let seconds = hhmm_seconds(digits(&word[1..], 4, 4)?);
        return Some(if bytes[0] == b'-' { -seconds } else { seconds });
    }
    let upper = word.to_ascii_uppercase();
    ZONES
        .iter()
        .find(|(name, _)| *name == upper)
        .map(|(_, value)| hhmm_seconds(*value))
}

pub(crate) fn parse(text: &str) -> Option<Parsed> {
    if !text.is_ascii() {
        return None;
    }
    let tokens: Vec<&str> = text.split(is_space).filter(|t| !t.is_empty()).collect();
    let mut rest = tokens.as_slice();

    if let Some(first) = rest.first() {
        let name = first.strip_suffix(',').unwrap_or(first);
        let has_comma = name.len() != first.len();
        let is_word = !name.is_empty() && name.bytes().all(|c| c.is_ascii_alphabetic());
        if is_word && (has_comma || DAY_NAMES.contains(&name.to_ascii_lowercase().as_str())) {
            rest = &rest[1..];
        }
    }

    let (day, month, year, time, zone) = match *rest {
        [day, month, year, time] => (day, month, year, time, None),
        [day, month, year, time, zone] => (day, month, year, time, Some(zone)),
        _ => return None,
    };

    let month = MONTHS
        .iter()
        .find(|(name, _)| name.eq_ignore_ascii_case(month))
        .map(|(_, n)| *n)?;
    let day = digits(day, 1, 2)?;
    let mut year = match year.len() {
        2 | 4 => digits(year, 2, 4)?,
        _ => return None,
    };
    // Python's two-digit year rule applies to any year that reads as under 100, `0001` included.
    if year < 100 {
        year += if year > 68 { 1900 } else { 2000 };
    }

    let parts: Vec<&str> = time.split(':').collect();
    let (hour, minute, second) = match parts.as_slice() {
        [h, m] => (digits(h, 1, 2)?, digits(m, 1, 2)?, 0),
        [h, m, s] => (digits(h, 1, 2)?, digits(m, 1, 2)?, digits(s, 1, 2)?),
        _ => return None,
    };

    let offset_seconds = match zone {
        None => None,
        Some(word) => Some(zone_seconds(word)?),
    };

    let local = Local {
        year,
        month,
        day,
        hour,
        minute,
        second,
        micro: 0,
    };
    local.is_valid().then_some(Parsed {
        local,
        offset_seconds,
    })
}
