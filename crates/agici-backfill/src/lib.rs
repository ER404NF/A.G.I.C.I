//! Backfill planning (ADR-0094): a Rust port of the pure half of `marketdata/backfill.py`.
//!
//! Partial by design: a payload outside the plain grammar returns `None` ("not mine") and the Python code decides.
#![forbid(unsafe_code)]

use serde_json::Value;
use sha2::{Digest, Sha256};

pub const NS_PER_SECOND: i64 = 1_000_000_000;
const NS_PER_DAY: i64 = 86_400 * NS_PER_SECOND;
pub const DAILY_SECONDS: i64 = 86_400;

/// `[start_ns, end_ns)`
pub type Interval = (i64, i64);

/// Sorted, with overlapping AND touching half-open intervals joined; empty ones dropped.
#[must_use]
pub fn merge_intervals(intervals: &[Interval]) -> Vec<Interval> {
    let mut sorted: Vec<Interval> = intervals.iter().copied().filter(|i| i.0 < i.1).collect();
    sorted.sort_unstable();
    let mut merged: Vec<Interval> = Vec::new();
    for (start, end) in sorted {
        match merged.last_mut() {
            Some(last) if start <= last.1 => last.1 = last.1.max(end),
            _ => merged.push((start, end)),
        }
    }
    merged
}

/// The parts of `window` that no `covered` interval touches.
#[must_use]
pub fn subtract_intervals(window: Interval, covered: &[Interval]) -> Vec<Interval> {
    let (start, end) = window;
    let mut result = Vec::new();
    let mut cursor = start;
    for (c_start, c_end) in merge_intervals(covered) {
        if c_end <= cursor {
            continue;
        }
        if c_start >= end {
            break;
        }
        if c_start > cursor {
            result.push((cursor, c_start.min(end)));
        }
        cursor = cursor.max(c_end);
        if cursor >= end {
            break;
        }
    }
    if cursor < end {
        result.push((cursor, end));
    }
    result
}

/// What still has to be fetched: never-requested time plus known gaps inside the window.
#[must_use]
pub fn missing_intervals(
    window: Interval,
    covered: &[Interval],
    open_gaps: &[Interval],
) -> Vec<Interval> {
    let (start, end) = window;
    let mut parts = subtract_intervals(window, covered);
    parts.extend(
        open_gaps
            .iter()
            .filter(|(s, e)| *s < end && *e > start)
            .map(|(s, e)| ((*s).max(start), (*e).min(end))),
    );
    merge_intervals(&parts)
}

const ADJUSTMENT_MODES: [&str; 6] = [
    "RAW",
    "SPLIT_ADJUSTED",
    "DIVIDEND_ADJUSTED",
    "SPINOFF_ADJUSTED",
    "ALL_PROVIDER_ADJUSTED",
    "DERIVED_CUSTOM",
];
const SESSION_POLICIES: [&str; 5] = [
    "REGULAR_ONLY",
    "EXTENDED",
    "ALL_PROVIDER",
    "CONTINUOUS",
    "REFERENCE_DAILY",
];

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Request {
    /// Lowercase canonical hyphenated form.
    pub instrument_id: String,
    pub provider_id: String,
    pub feed_id: String,
    pub timeframe_seconds: i64,
    pub start_ns: i64,
    pub end_ns: i64,
    pub adjustment_mode: String,
    pub session_policy: String,
}

fn canonical_uuid(text: &str) -> Option<String> {
    let b = text.as_bytes();
    let shaped = b.len() == 36
        && [8, 13, 18, 23].iter().all(|&i| b[i] == b'-')
        && b.iter()
            .enumerate()
            .all(|(i, c)| [8, 13, 18, 23].contains(&i) || c.is_ascii_hexdigit());
    shaped.then(|| text.to_ascii_lowercase())
}

/// An integer as `_integer` reads it, restricted to a JSON integer or a plain decimal string.
fn integer(value: &Value) -> Option<i64> {
    match value {
        Value::Number(n) if n.is_i64() => n.as_i64(),
        Value::String(s) => {
            let digits = s.strip_prefix('-').unwrap_or(s);
            (!digits.is_empty() && digits.bytes().all(|c| c.is_ascii_digit()))
                .then(|| s.parse().ok())?
        }
        _ => None,
    }
}

impl Request {
    /// The request a payload describes, or `None` if it is outside the plain grammar or invalid.
    #[must_use]
    pub fn from_payload(payload: &Value) -> Option<Self> {
        let object = payload.as_object()?;
        let text = |key: &str| object.get(key)?.as_str().map(str::to_string);
        let choice = |key: &str, allowed: &[&str], default: &str| -> Option<String> {
            match object.get(key) {
                None => Some(default.to_string()),
                Some(Value::String(s)) if allowed.contains(&s.as_str()) => Some(s.clone()),
                Some(_) => None,
            }
        };
        let request = Self {
            instrument_id: canonical_uuid(object.get("instrument_id")?.as_str()?)?,
            provider_id: text("provider_id")?,
            feed_id: text("feed_id")?,
            timeframe_seconds: integer(object.get("timeframe_seconds")?)?,
            start_ns: integer(object.get("start_ns")?)?,
            end_ns: integer(object.get("end_ns")?)?,
            adjustment_mode: choice("adjustment_mode", &ADJUSTMENT_MODES, "RAW")?,
            session_policy: choice("session_policy", &SESSION_POLICIES, "ALL_PROVIDER")?,
        };
        (request.timeframe_seconds >= 1 && request.start_ns < request.end_ns).then_some(request)
    }

    /// `json.dumps(payload, sort_keys=True, separators=(",", ":"))`, ASCII-escaped like Python's default.
    #[must_use]
    pub fn canonical_json(&self) -> String {
        format!(
            "{{\"adjustment_mode\":{},\"data_kind\":\"BAR\",\"end_ns\":{},\"feed_id\":{},\"instrument_id\":{},\
             \"provider_id\":{},\"session_policy\":{},\"start_ns\":{},\"timeframe_seconds\":{}}}",
            json_string(&self.adjustment_mode),
            self.end_ns,
            json_string(&self.feed_id),
            json_string(&self.instrument_id),
            json_string(&self.provider_id),
            json_string(&self.session_policy),
            self.start_ns,
            self.timeframe_seconds
        )
    }

    /// Derived from every semantic field: the same request is the same job.
    #[must_use]
    pub fn idempotency_key(&self) -> String {
        let digest = Sha256::digest(self.canonical_json().as_bytes());
        let hex: String = digest.iter().map(|b| format!("{b:02x}")).collect();
        format!("backfill:{}", &hex[..40])
    }

    fn series(&self) -> (&str, &str, &str, i64, &str, &str) {
        (
            &self.instrument_id,
            &self.provider_id,
            &self.feed_id,
            self.timeframe_seconds,
            &self.adjustment_mode,
            &self.session_policy,
        )
    }
}

/// A JSON string as Python's `json.dumps` writes it with `ensure_ascii=True`.
fn json_string(text: &str) -> String {
    let mut out = String::with_capacity(text.len() + 2);
    out.push('"');
    for c in text.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            c if (' '..='~').contains(&c) || c == '\u{7f}' => out.push(c),
            c => {
                let mut units = [0_u16; 2];
                for unit in c.encode_utf16(&mut units) {
                    out.push_str(&format!("\\u{unit:04x}"));
                }
            }
        }
    }
    out.push('"');
    out
}

/// Overlapping or touching ranges of the SAME series become one request. Different provider, feed, adjustment,
/// timeframe, session policy or instrument are never merged. Sorted by instrument, provider, start.
#[must_use]
pub fn coalesce_requests(requests: &[Request]) -> Vec<Request> {
    let mut groups: Vec<Vec<&Request>> = Vec::new();
    for request in requests {
        match groups
            .iter_mut()
            .find(|g| g[0].series() == request.series())
        {
            Some(group) => group.push(request),
            None => groups.push(vec![request]),
        }
    }
    let mut out = Vec::new();
    for group in groups {
        let template = group[0];
        let ranges: Vec<Interval> = group.iter().map(|r| (r.start_ns, r.end_ns)).collect();
        for (start, end) in merge_intervals(&ranges) {
            out.push(Request {
                start_ns: start,
                end_ns: end,
                ..template.clone()
            });
        }
    }
    out.sort_by(|a, b| {
        (&a.instrument_id, &a.provider_id, a.start_ns).cmp(&(
            &b.instrument_id,
            &b.provider_id,
            b.start_ns,
        ))
    });
    out
}

/// What a provider cannot serve (the fields of `SourceLimits` the planner reads).
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Limits {
    pub recent_history_restriction_minutes: Option<i64>,
    pub intraday_history_days: Option<i64>,
    /// `YYYY-MM-DD`
    pub history_start: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Clamped {
    pub interval: Option<Interval>,
    pub notes: Vec<String>,
}

/// Days since the epoch of a `YYYY-MM-DD` date, or `None`.
fn epoch_days(date: &str) -> Option<i64> {
    let b = date.as_bytes();
    if b.len() != 10 || b[4] != b'-' || b[7] != b'-' {
        return None;
    }
    let num = |start: usize, end: usize| -> Option<i64> {
        let part = date.get(start..end)?;
        if part.bytes().all(|c| c.is_ascii_digit()) {
            part.parse().ok()
        } else {
            None
        }
    };
    let (y, m, d) = (num(0, 4)?, num(5, 7)?, num(8, 10)?);
    let leap = y % 4 == 0 && (y % 100 != 0 || y % 400 == 0);
    let dim = match m {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => 28 + i64::from(leap),
        _ => return None,
    };
    if !(1..=9999).contains(&y) || !(1..=dim).contains(&d) {
        return None;
    }
    let y2 = if m <= 2 { y - 1 } else { y };
    let era = y2.div_euclid(400);
    let yoe = y2 - era * 400;
    let doy = (153 * ((m + 9) % 12) + 2) / 5 + d - 1;
    Some(era * 146_097 + yoe * 365 + yoe / 4 - yoe / 100 + doy - 719_468)
}

/// Apply what the provider cannot serve: the newest window (a gap there waits, it is not fetched), intraday history
/// depth and the start of history. `None` if an input is outside the plain grammar.
#[must_use]
pub fn clamp_to_provider(
    interval: Interval,
    timeframe_seconds: i64,
    limits: Option<&Limits>,
    now_ns: i64,
) -> Option<Clamped> {
    let Some(limits) = limits else {
        return Some(Clamped {
            interval: Some(interval),
            notes: Vec::new(),
        });
    };
    let (mut start, mut end) = interval;
    let mut notes = Vec::new();
    if let Some(minutes) = limits
        .recent_history_restriction_minutes
        .filter(|m| *m != 0)
    {
        let cutoff = now_ns.checked_sub(minutes.checked_mul(60 * NS_PER_SECOND)?)?;
        if end > cutoff {
            end = cutoff;
            notes.push(
                "newest window withheld by the provider: it waits, it is not fetched".to_string(),
            );
        }
    }
    if let Some(days) = limits.intraday_history_days.filter(|d| *d != 0)
        && timeframe_seconds < DAILY_SECONDS
    {
        let oldest = now_ns.checked_sub(days.checked_mul(NS_PER_DAY)?)?;
        if start < oldest {
            start = oldest;
            notes.push(format!("intraday history is limited to {days} days"));
        }
    }
    if let Some(first) = limits.history_start.as_deref().filter(|s| !s.is_empty()) {
        let first_ns = epoch_days(first)?.checked_mul(NS_PER_DAY)?;
        if start < first_ns {
            start = first_ns;
            notes.push(format!("the provider has no history before {first}"));
        }
    }
    Some(Clamped {
        interval: (start < end).then_some((start, end)),
        notes,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn touching_intervals_join_and_empty_ones_vanish() {
        assert_eq!(
            merge_intervals(&[(5, 9), (1, 3), (3, 4), (7, 7), (8, 12)]),
            [(1, 4), (5, 12)]
        );
    }

    #[test]
    fn subtraction_and_missing_work_on_the_window() {
        assert_eq!(
            subtract_intervals((0, 100), &[(10, 20), (15, 30), (90, 120)]),
            [(0, 10), (30, 90)]
        );
        assert_eq!(
            missing_intervals((0, 100), &[(0, 50)], &[(40, 60), (200, 300)]),
            [(40, 100)]
        );
    }

    fn payload() -> Value {
        json!({"instrument_id": "11111111-1111-4111-8111-111111111111", "provider_id": "alpaca", "feed_id": "iex",
               "timeframe_seconds": 60, "start_ns": 1, "end_ns": 2})
    }

    #[test]
    fn a_payload_round_trips_to_a_stable_key() {
        let request = Request::from_payload(&payload()).unwrap();
        assert_eq!(request.adjustment_mode, "RAW");
        assert_eq!(request.session_policy, "ALL_PROVIDER");
        assert!(
            request
                .canonical_json()
                .starts_with("{\"adjustment_mode\":\"RAW\",\"data_kind\":\"BAR\"")
        );
        assert!(
            request.idempotency_key().starts_with("backfill:")
                && request.idempotency_key().len() == 49
        );
    }

    #[test]
    fn non_ascii_is_escaped_like_python() {
        assert_eq!(
            json_string("a\"b\\c\n\u{e9}\u{1f600}"),
            "\"a\\\"b\\\\c\\n\\u00e9\\ud83d\\ude00\""
        );
    }

    #[test]
    fn what_it_does_not_read_it_leaves_to_python() {
        let mut p = payload();
        p["timeframe_seconds"] = json!(60.0);
        assert!(Request::from_payload(&p).is_none());
        p = payload();
        p["instrument_id"] = json!("{11111111-1111-4111-8111-111111111111}");
        assert!(Request::from_payload(&p).is_none());
        p = payload();
        p["end_ns"] = json!(1);
        assert!(Request::from_payload(&p).is_none());
    }
}
