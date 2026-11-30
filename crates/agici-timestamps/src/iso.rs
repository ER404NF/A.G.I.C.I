//! The ISO 8601 / RFC 3339 shapes real feeds use, read exactly as CPython 3.13's
//! `datetime.fromisoformat` reads them.
//!
//! `fromisoformat` accepts much more (week dates, any single character as the date/time separator,
//! a fraction on the minutes, `24:00`, an offset with seconds, ...). None of that is ported: a text
//! outside the grammar below, or with values `datetime` would refuse, is answered with `None`
//! ("not mine"), and the Python reference decides. Inside the grammar the two must agree, which the
//! differential tests check.
//!
//! ```text
//! text  := date [ ('T' | ' ') time [ zone ] ]
//! date  := YYYY-MM-DD | YYYYMMDD
//! time  := HH:MM [ :SS [ .f+ ] ] | HHMM [ SS [ .f+ ] ]
//! zone  := Z | (+|-) HH | (+|-) HHMM | (+|-) HH:MM       (the offset must be under 24 hours)
//! ```

use crate::Parsed;
use crate::calendar::Local;

const SECONDS_PER_DAY: i64 = 86_400;

fn digit(bytes: &[u8], index: usize) -> Option<i64> {
    match bytes.get(index) {
        Some(c) if c.is_ascii_digit() => Some(i64::from(c - b'0')),
        _ => None,
    }
}

/// `len` ASCII digits starting at `start`, as a number.
fn number(bytes: &[u8], start: usize, len: usize) -> Option<i64> {
    let mut value = 0;
    for index in start..start + len {
        value = value * 10 + digit(bytes, index)?;
    }
    Some(value)
}

/// A fraction of a second as microseconds. Digits past the sixth are dropped, never rounded.
fn fraction_micros(digits: &[u8]) -> i64 {
    let mut value = 0;
    let mut count = 0;
    for &d in digits.iter().take(6) {
        value = value * 10 + i64::from(d - b'0');
        count += 1;
    }
    while count < 6 {
        value *= 10;
        count += 1;
    }
    value
}

/// `Some(None)` no zone, `Some(Some(seconds_east))` an explicit offset, `None` outside the grammar.
fn zone(rest: &[u8]) -> Option<Option<i64>> {
    match rest {
        [] => Some(None),
        [b'Z'] => Some(Some(0)),
        [sign @ (b'+' | b'-'), tail @ ..] => {
            let (hours, minutes) = match tail {
                [_, _] => (number(tail, 0, 2)?, 0),
                [_, _, _, _] => (number(tail, 0, 2)?, number(tail, 2, 2)?),
                [_, _, b':', _, _] => (number(tail, 0, 2)?, number(tail, 3, 2)?),
                _ => return None,
            };
            let seconds = hours * 3600 + minutes * 60;
            if seconds >= SECONDS_PER_DAY {
                return None;
            }
            Some(Some(if *sign == b'-' { -seconds } else { seconds }))
        }
        _ => None,
    }
}

pub(crate) fn parse(text: &str) -> Option<Parsed> {
    let bytes = text.as_bytes();
    if !bytes.is_ascii() {
        return None;
    }
    let (year, month, day, mut i) = if bytes.len() >= 10 && bytes[4] == b'-' && bytes[7] == b'-' {
        (
            number(bytes, 0, 4)?,
            number(bytes, 5, 2)?,
            number(bytes, 8, 2)?,
            10,
        )
    } else if bytes.len() >= 8 {
        (
            number(bytes, 0, 4)?,
            number(bytes, 4, 2)?,
            number(bytes, 6, 2)?,
            8,
        )
    } else {
        return None;
    };
    let mut local = Local {
        year,
        month,
        day,
        hour: 0,
        minute: 0,
        second: 0,
        micro: 0,
    };
    if i == bytes.len() {
        return local.is_valid().then_some(Parsed {
            local,
            offset_seconds: None,
        });
    }
    if !matches!(bytes[i], b'T' | b' ') {
        return None;
    }
    i += 1;

    local.hour = number(bytes, i, 2)?;
    let extended = bytes.get(i + 2) == Some(&b':');
    let mut j = i + if extended { 3 } else { 2 };
    local.minute = number(bytes, j, 2)?;
    j += 2;
    let has_seconds = if extended {
        bytes.get(j) == Some(&b':')
    } else {
        digit(bytes, j).is_some()
    };
    if has_seconds {
        if extended {
            j += 1;
        }
        local.second = number(bytes, j, 2)?;
        j += 2;
        if bytes.get(j) == Some(&b'.') {
            j += 1;
            let start = j;
            while digit(bytes, j).is_some() {
                j += 1;
            }
            if j == start {
                return None;
            }
            local.micro = fraction_micros(&bytes[start..j]);
        }
    }

    let offset_seconds = zone(&bytes[j..])?;
    local.is_valid().then_some(Parsed {
        local,
        offset_seconds,
    })
}
