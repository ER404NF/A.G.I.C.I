//! The Coinbase Exchange candles core (ADR-0092): a Rust port of the network-free part of
//! `marketdata/providers/coinbase_exchange.py` and `chunking.py`.
//!
//! Coinbase returns `[time, low, high, open, close, volume]`, newest first, and omits buckets with no trades: an
//! absent bucket is never filled (M4.22). A bar that breaks its OHLC invariants is rejected and counted, never
//! clamped (M4.39). Numbers keep the digits the provider sent (M4.35).
//!
//! Partial by design: the reader accepts only an array of arrays of JSON numbers. Anything else returns `None`
//! ("not mine") and the Python adapter decides, including every error classification.
#![forbid(unsafe_code)]

use std::cmp::Ordering;
use std::collections::BTreeMap;

pub const NS_PER_SECOND: i64 = 1_000_000_000;
pub const MAX_CANDLES: i64 = 300;

/// A window `[start_ns, end_ns)` of one request.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Chunk {
    pub start_ns: i64,
    pub end_ns: i64,
}

/// Windows aligned to the timeframe, covering the range exactly, at most `max_candles` each.
/// `None` on a non-positive argument or an overflow.
#[must_use]
pub fn plan_chunks(
    start_ns: i64,
    end_ns: i64,
    timeframe_seconds: i64,
    max_candles: i64,
) -> Option<Vec<Chunk>> {
    if timeframe_seconds < 1 || max_candles < 1 {
        return None;
    }
    if start_ns >= end_ns {
        return Some(Vec::new());
    }
    let span = timeframe_seconds.checked_mul(NS_PER_SECOND)?;
    let ceil = |v: i64| -> Option<i64> {
        let rem = v.rem_euclid(span);
        if rem == 0 {
            Some(v)
        } else {
            v.checked_add(span - rem)
        }
    };
    let last_end = ceil(end_ns)?;
    let window = max_candles.checked_mul(span)?;
    let mut chunks = Vec::new();
    let mut cursor = start_ns - start_ns.rem_euclid(span);
    while cursor < last_end {
        let chunk = Chunk {
            start_ns: cursor,
            end_ns: cursor.checked_add(window)?.min(last_end),
        };
        chunks.push(chunk);
        if chunk.end_ns >= last_end {
            break;
        }
        cursor = cursor.checked_add(window)?;
    }
    Some(chunks)
}

/// `YYYY-MM-DDTHH:MM:SSZ` for a whole number of seconds since the epoch (years 1 to 9999).
#[must_use]
pub fn iso_seconds(seconds: i64) -> Option<String> {
    let days = seconds.div_euclid(86_400);
    let rest = seconds.rem_euclid(86_400);
    // civil_from_days (Howard Hinnant)
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + i64::from(month <= 2);
    if !(1..=9999).contains(&year) {
        return None;
    }
    Some(format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z",
        rest / 3600,
        rest % 3600 / 60,
        rest % 60
    ))
}

/// The `start` and `end` query parameters of a window. The provider treats `end` as inclusive, so it stops one
/// second short of the exclusive end, and the next window's first bucket is not fetched twice.
#[must_use]
pub fn candle_query(chunk: Chunk) -> Option<(String, String)> {
    if chunk.start_ns % NS_PER_SECOND != 0 || chunk.end_ns % NS_PER_SECOND != 0 {
        return None;
    }
    Some((
        iso_seconds(chunk.start_ns / NS_PER_SECOND)?,
        iso_seconds(chunk.end_ns / NS_PER_SECOND - 1)?,
    ))
}

/// One bar in canonical form: the numbers as the provider's own text.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Bar {
    pub start_ns: i64,
    pub end_ns: i64,
    pub open: String,
    pub high: String,
    pub low: String,
    pub close: String,
    pub volume: String,
    /// Not yet past its settle delay (`PROVISIONAL`); otherwise `SETTLED_BY_POLICY`.
    pub provisional: bool,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Mapped {
    pub bars: Vec<Bar>,
    pub rejected: u32,
}

// -- reading the body -----------------------------------------------------------------------------

/// A JSON number text (strict grammar), or `None`.
fn number_end(b: &[u8], mut i: usize) -> Option<usize> {
    if b.get(i) == Some(&b'-') {
        i += 1;
    }
    match b.get(i) {
        Some(b'0') => i += 1,
        Some(b'1'..=b'9') => {
            while b.get(i).is_some_and(u8::is_ascii_digit) {
                i += 1;
            }
        }
        _ => return None,
    }
    if b.get(i) == Some(&b'.') {
        i += 1;
        let start = i;
        while b.get(i).is_some_and(u8::is_ascii_digit) {
            i += 1;
        }
        if i == start {
            return None;
        }
    }
    if matches!(b.get(i), Some(b'e' | b'E')) {
        i += 1;
        if matches!(b.get(i), Some(b'+' | b'-')) {
            i += 1;
        }
        let start = i;
        while b.get(i).is_some_and(u8::is_ascii_digit) {
            i += 1;
        }
        if i == start {
            return None;
        }
    }
    Some(i)
}

fn skip_ws(b: &[u8], mut i: usize) -> usize {
    while matches!(b.get(i), Some(b' ' | b'\t' | b'\n' | b'\r')) {
        i += 1;
    }
    i
}

/// `[[n, n, ...], ...]` as the number texts of each row; each row needs at least six cells.
fn read_rows(body: &str) -> Option<Vec<Vec<&str>>> {
    let b = body.as_bytes();
    let mut i = skip_ws(b, 0);
    if b.get(i) != Some(&b'[') {
        return None;
    }
    i = skip_ws(b, i + 1);
    let mut rows = Vec::new();
    if b.get(i) == Some(&b']') {
        return (skip_ws(b, i + 1) == b.len()).then_some(rows);
    }
    loop {
        if b.get(i) != Some(&b'[') {
            return None;
        }
        i = skip_ws(b, i + 1);
        let mut cells = Vec::new();
        loop {
            let end = number_end(b, i)?;
            cells.push(&body[i..end]);
            i = skip_ws(b, end);
            match b.get(i) {
                Some(b',') => i = skip_ws(b, i + 1),
                Some(b']') => {
                    i = skip_ws(b, i + 1);
                    break;
                }
                _ => return None,
            }
        }
        if cells.len() < 6 {
            return None;
        }
        rows.push(cells);
        match b.get(i) {
            Some(b',') => i = skip_ws(b, i + 1),
            Some(b']') => return (skip_ws(b, i + 1) == b.len()).then_some(rows),
            _ => return None,
        }
    }
}

// -- decimal comparison on the provider's text ----------------------------------------------------

/// A number as sign, significant digits (no leading or trailing zeros) and the exponent of its last digit.
struct Dec {
    negative: bool,
    digits: Vec<u8>,
    exponent: i64,
}

impl Dec {
    fn parse(text: &str) -> Option<Self> {
        let (negative, rest) = text.strip_prefix('-').map_or((false, text), |r| (true, r));
        let (mantissa, exp) = match rest.split_once(['e', 'E']) {
            Some((m, e)) => (m, e.parse::<i64>().ok()?),
            None => (rest, 0),
        };
        let (int, frac) = mantissa.split_once('.').unwrap_or((mantissa, ""));
        let mut digits: Vec<u8> = int.bytes().chain(frac.bytes()).collect();
        let mut exponent = exp.checked_sub(i64::try_from(frac.len()).ok()?)?;
        let lead = digits.iter().take_while(|d| **d == b'0').count();
        digits.drain(..lead);
        while digits.last() == Some(&b'0') {
            digits.pop();
            exponent = exponent.checked_add(1)?;
        }
        Some(Self {
            negative,
            digits,
            exponent,
        })
    }

    fn is_zero(&self) -> bool {
        self.digits.is_empty()
    }

    fn magnitude_cmp(&self, other: &Self) -> Ordering {
        let adjusted =
            |d: &Self| d.exponent + i64::try_from(d.digits.len()).unwrap_or(i64::MAX) - 1;
        adjusted(self).cmp(&adjusted(other)).then_with(|| {
            let width = self.digits.len().max(other.digits.len());
            let pad = |d: &Self| {
                let mut v = d.digits.clone();
                v.resize(width, b'0');
                v
            };
            pad(self).cmp(&pad(other))
        })
    }

    fn cmp(&self, other: &Self) -> Ordering {
        match (self.is_zero(), other.is_zero()) {
            (true, true) => Ordering::Equal,
            (true, false) => {
                if other.negative {
                    Ordering::Greater
                } else {
                    Ordering::Less
                }
            }
            (false, true) => {
                if self.negative {
                    Ordering::Less
                } else {
                    Ordering::Greater
                }
            }
            _ => match (self.negative, other.negative) {
                (false, true) => Ordering::Greater,
                (true, false) => Ordering::Less,
                (false, false) => self.magnitude_cmp(other),
                (true, true) => other.magnitude_cmp(self),
            },
        }
    }
}

// -- mapping --------------------------------------------------------------------------------------

/// Map the response bodies of every window of a request to canonical bars, or `None` if any body is outside the
/// grammar (the Python adapter then decides). `bodies[i]` answers window `i` of [`plan_chunks`].
#[must_use]
pub fn map_bars(
    timeframe_seconds: i64,
    start_ns: i64,
    end_ns: i64,
    now_ns: i64,
    settle_after_seconds: i64,
    bodies: &[&str],
) -> Option<Mapped> {
    let chunks = plan_chunks(start_ns, end_ns, timeframe_seconds, MAX_CANDLES)?;
    if chunks.len() != bodies.len() || settle_after_seconds < 0 {
        return None;
    }
    let span = timeframe_seconds.checked_mul(NS_PER_SECOND)?;
    let settle = settle_after_seconds.checked_mul(NS_PER_SECOND)?;
    let mut bars: BTreeMap<i64, Bar> = BTreeMap::new();
    let mut rejected = 0_u32;
    for (chunk, body) in chunks.iter().zip(bodies) {
        for row in read_rows(body)? {
            let time = row[0];
            // the candle time must be a whole number of seconds: a fraction or exponent is rejected
            if time.contains(['.', 'e', 'E']) {
                rejected += 1;
                continue;
            }
            let seconds: i64 = time.parse().ok()?;
            let bar_start = seconds.checked_mul(NS_PER_SECOND)?;
            if !(chunk.start_ns..chunk.end_ns).contains(&bar_start) {
                continue; // another window owns it
            }
            if bar_start < 0 {
                rejected += 1;
                continue;
            }
            let bar_end = bar_start.checked_add(span)?;
            let (low, high, open, close, volume) = (row[1], row[2], row[3], row[4], row[5]);
            let d = |t: &str| Dec::parse(t);
            let (dl, dh, dopen, dclose, dv) = (d(low)?, d(high)?, d(open)?, d(close)?, d(volume)?);
            let inside =
                |v: &Dec| dl.cmp(v) != Ordering::Greater && v.cmp(&dh) != Ordering::Greater;
            if !(inside(&dopen) && inside(&dclose)) || (dv.negative && !dv.is_zero()) {
                rejected += 1; // never clamped
                continue;
            }
            if (start_ns..end_ns).contains(&bar_start) {
                bars.insert(
                    bar_start,
                    Bar {
                        start_ns: bar_start,
                        end_ns: bar_end,
                        open: open.to_string(),
                        high: high.to_string(),
                        low: low.to_string(),
                        close: close.to_string(),
                        volume: volume.to_string(),
                        provisional: now_ns < bar_end.checked_add(settle)?,
                    },
                );
            }
        }
    }
    Some(Mapped {
        bars: bars.into_values().collect(),
        rejected,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const T0: i64 = 1_767_225_600;

    fn ns(s: i64) -> i64 {
        s * NS_PER_SECOND
    }

    #[test]
    fn windows_cover_the_range_in_at_most_300_candles() {
        let chunks = plan_chunks(ns(T0), ns(T0 + 700 * 60), 60, 300).unwrap();
        assert_eq!(chunks.len(), 3);
        assert_eq!(
            chunks[0],
            Chunk {
                start_ns: ns(T0),
                end_ns: ns(T0 + 300 * 60)
            }
        );
        assert_eq!(chunks[2].end_ns, ns(T0 + 700 * 60));
        assert!(plan_chunks(5, 5, 60, 300).unwrap().is_empty());
        assert!(plan_chunks(0, 10, 0, 300).is_none());
    }

    #[test]
    fn the_query_stops_one_second_short() {
        let (s, e) = candle_query(Chunk {
            start_ns: ns(T0),
            end_ns: ns(T0 + 600),
        })
        .unwrap();
        assert_eq!(
            (s.as_str(), e.as_str()),
            ("2026-01-01T00:00:00Z", "2026-01-01T00:09:59Z")
        );
    }

    #[test]
    fn maps_the_column_order_and_keeps_digits() {
        let body = format!(
            "[[{}, 99, 102, 100, 101, 1],[{}, 100, 103, 101, 102.5, 3.25]]",
            T0 + 60,
            T0
        );
        let m = map_bars(60, ns(T0), ns(T0 + 600), ns(T0 + 10_000_000), 90, &[&body]).unwrap();
        assert_eq!(m.rejected, 0);
        assert_eq!(
            m.bars.iter().map(|b| b.start_ns).collect::<Vec<_>>(),
            [ns(T0), ns(T0 + 60)]
        );
        let first = &m.bars[0];
        assert_eq!(
            (first.open.as_str(), first.high.as_str(), first.low.as_str()),
            ("101", "103", "100")
        );
        assert_eq!(
            (first.close.as_str(), first.volume.as_str()),
            ("102.5", "3.25")
        );
        assert!(!first.provisional);
    }

    #[test]
    fn an_ohlc_break_is_rejected_and_counted() {
        let body = format!(
            "[[{T0}, 99, 98, 100, 100.5, 2],[{}, 99, 101, 100, 100.5, 2]]",
            T0 + 60
        );
        let m = map_bars(60, ns(T0), ns(T0 + 600), 0, 90, &[&body]).unwrap();
        assert_eq!((m.bars.len(), m.rejected), (1, 1));
        assert!(m.bars[0].provisional);
    }

    #[test]
    fn what_it_does_not_read_it_leaves_to_python() {
        for body in [
            "",
            "{}",
            "[1]",
            "[[1,2,3]]",
            "[[1700000000, \"x\", 1, 1, 1, 1]]",
            "[[1,2,3,4,5,6]] x",
        ] {
            assert!(map_bars(60, 0, ns(600), 0, 90, &[body]).is_none(), "{body}");
        }
    }
}
