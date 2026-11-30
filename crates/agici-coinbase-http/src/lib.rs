//! The Coinbase Exchange public candles client (ADR-0093): the transport half of
//! `marketdata/providers/coinbase_exchange.py`.
//!
//! One GET per window, in order; the first failure ends the fetch, as in the adapter. Public data only: the
//! client has no authentication code and sends just `User-Agent` and `Accept`. Error text carries no URL, header
//! or key.
#![forbid(unsafe_code)]

use std::fmt;
use std::time::Duration;

use agici_coinbase::{Bar, Chunk, NS_PER_SECOND, candle_query, map_bars, plan_chunks};

pub const BASE_URL: &str = "https://api.exchange.coinbase.com";
pub const USER_AGENT: &str = "trading-platform-research/0.1";
const GRANULARITIES: [i64; 6] = [60, 300, 900, 3600, 21_600, 86_400];

/// The adapter's error categories (M4.98). Only `RateLimit` and `Transient` may be retried.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Category {
    Auth,
    RateLimit,
    NotFound,
    InvalidRequest,
    Transient,
    Parse,
    Schema,
    /// A well-shaped body this client does not interpret; the Python adapter must be used.
    Unknown,
}

impl Category {
    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Auth => "AUTH",
            Self::RateLimit => "RATE_LIMIT",
            Self::NotFound => "NOT_FOUND",
            Self::InvalidRequest => "INVALID_REQUEST",
            Self::Transient => "TRANSIENT",
            Self::Parse => "PARSE",
            Self::Schema => "SCHEMA",
            Self::Unknown => "UNKNOWN",
        }
    }

    #[must_use]
    pub const fn retryable(self) -> bool {
        matches!(self, Self::RateLimit | Self::Transient)
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct FetchError {
    pub category: Category,
    pub message: String,
    pub http_status: Option<u16>,
    pub retry_after_seconds: Option<f64>,
}

impl FetchError {
    fn new(category: Category, message: impl Into<String>) -> Self {
        Self {
            category,
            message: message.into(),
            http_status: None,
            retry_after_seconds: None,
        }
    }
}

impl fmt::Display for FetchError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.category.as_str(), self.message)
    }
}

impl std::error::Error for FetchError {}

/// `float(header)` as Python reads a `Retry-After`: surrounding whitespace allowed, single underscores between
/// digits allowed, anything else is "none".
fn retry_after(header: Option<&str>) -> Option<f64> {
    let text = header?.trim_matches(|c: char| c.is_whitespace() || (''..='').contains(&c));
    let bytes = text.as_bytes();
    let mut cleaned = String::with_capacity(text.len());
    for (i, c) in text.char_indices() {
        if c == '_' {
            let digit =
                |j: Option<usize>| j.and_then(|j| bytes.get(j)).is_some_and(u8::is_ascii_digit);
            if !(digit(i.checked_sub(1)) && digit(Some(i + 1))) {
                return None;
            }
        } else {
            cleaned.push(c);
        }
    }
    cleaned.parse::<f64>().ok()
}

/// The adapter's `_raise_for_status`: `None` below 400, otherwise the classified error.
#[must_use]
pub fn classify_status(status: u16, retry_after_header: Option<&str>) -> Option<FetchError> {
    if status < 400 {
        return None;
    }
    let after = retry_after(retry_after_header);
    let detail = format!("HTTP {status}");
    let (category, message, keep_after) = match status {
        429 => (Category::RateLimit, detail, true),
        404 => (Category::NotFound, "unknown product".to_string(), false),
        401 | 403 => (Category::Auth, detail, false),
        400..=499 => (Category::InvalidRequest, detail, false),
        _ => (Category::Transient, detail, true),
    };
    Some(FetchError {
        category,
        message,
        http_status: Some(status),
        retry_after_seconds: if keep_after { after } else { None },
    })
}

/// What the body of one window is: rows the core can read, or the reason it cannot.
fn check_body(body: &str) -> Result<(), FetchError> {
    let value: serde_json::Value = match serde_json::from_str(body) {
        Ok(value) => value,
        Err(_) if body.contains("NaN") || body.contains("Infinity") => {
            return Err(FetchError::new(
                Category::Unknown,
                "a non-finite number: use the Python adapter",
            ));
        }
        Err(_) => return Err(FetchError::new(Category::Parse, "the response is not JSON")),
    };
    let well_shaped = value.as_array().is_some_and(|rows| {
        rows.iter()
            .all(|r| r.as_array().is_some_and(|cells| cells.len() >= 6))
    });
    if well_shaped {
        Ok(())
    } else {
        Err(FetchError::new(
            Category::Schema,
            "unexpected candle response shape",
        ))
    }
}

/// One answer exactly as received (M4.54): what was asked and what came back.
#[derive(Clone, Debug)]
pub struct RawAnswer {
    pub path: String,
    pub query_start: String,
    pub query_end: String,
    pub status: u16,
    pub body: Vec<u8>,
}

#[derive(Clone, Debug)]
pub struct Fetched {
    pub bars: Vec<Bar>,
    pub rejected: u32,
    pub request_count: usize,
    pub raw: Vec<RawAnswer>,
}

#[derive(Clone, Debug)]
pub struct CoinbaseClient {
    http: reqwest::Client,
    base_url: String,
}

impl CoinbaseClient {
    /// # Errors
    /// If the HTTP client cannot be built.
    pub fn new(base_url: &str, timeout: Duration) -> Result<Self, FetchError> {
        let http = reqwest::Client::builder()
            .user_agent(USER_AGENT)
            .timeout(timeout)
            .build()
            .map_err(|e| FetchError::new(Category::Unknown, format!("no HTTP client: {e}")))?;
        Ok(Self {
            http,
            base_url: base_url.trim_end_matches('/').to_string(),
        })
    }

    /// Candles of `product` over `[start_ns, end_ns)` at `timeframe_seconds`.
    ///
    /// # Errors
    /// A [`FetchError`] of the adapter's categories; nothing is requested for a bad product or granularity.
    pub async fn fetch_bars(
        &self,
        provider_symbol: &str,
        timeframe_seconds: i64,
        start_ns: i64,
        end_ns: i64,
        now_ns: i64,
        settle_after_seconds: i64,
    ) -> Result<Fetched, FetchError> {
        if !GRANULARITIES.contains(&timeframe_seconds) {
            return Err(FetchError::new(
                Category::InvalidRequest,
                "unsupported timeframe",
            ));
        }
        let product = provider_symbol.to_ascii_uppercase();
        if product.is_empty()
            || !product
                .bytes()
                .all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == b'-')
        {
            return Err(FetchError::new(
                Category::InvalidRequest,
                "not a Coinbase product id",
            ));
        }
        let invalid = || FetchError::new(Category::InvalidRequest, "the range cannot be planned");
        let chunks: Vec<Chunk> = plan_chunks(
            start_ns,
            end_ns,
            timeframe_seconds,
            agici_coinbase::MAX_CANDLES,
        )
        .ok_or_else(invalid)?;

        let mut raw = Vec::with_capacity(chunks.len());
        let mut bodies = Vec::with_capacity(chunks.len());
        for chunk in &chunks {
            let (query_start, query_end) = candle_query(*chunk).ok_or_else(invalid)?;
            let path = format!("/products/{product}/candles");
            let url = format!(
                "{}{path}?granularity={timeframe_seconds}&start={query_start}&end={query_end}",
                self.base_url
            );
            let response = self
                .http
                .get(&url)
                .header("Accept", "application/json")
                .send()
                .await
                .map_err(|e| {
                    if e.is_timeout() {
                        FetchError::new(Category::Transient, "request timed out")
                    } else {
                        FetchError::new(Category::Transient, "network error")
                    }
                })?;
            let status = response.status().as_u16();
            let header = response
                .headers()
                .get("retry-after")
                .and_then(|v| v.to_str().ok())
                .map(str::to_string);
            if let Some(error) = classify_status(status, header.as_deref()) {
                return Err(error);
            }
            let body = response
                .bytes()
                .await
                .map_err(|_| FetchError::new(Category::Transient, "network error"))?
                .to_vec();
            let text = std::str::from_utf8(&body)
                .map_err(|_| FetchError::new(Category::Parse, "the response is not JSON"))?;
            check_body(text)?;
            bodies.push(text.to_string());
            raw.push(RawAnswer {
                path,
                query_start,
                query_end,
                status,
                body,
            });
        }

        let refs: Vec<&str> = bodies.iter().map(String::as_str).collect();
        let mapped = map_bars(
            timeframe_seconds,
            start_ns,
            end_ns,
            now_ns,
            settle_after_seconds,
            &refs,
        )
        .ok_or_else(|| {
            FetchError::new(
                Category::Unknown,
                "a candle cell this client does not read: use the Python adapter",
            )
        })?;
        Ok(Fetched {
            bars: mapped.bars,
            rejected: mapped.rejected,
            request_count: chunks.len(),
            raw,
        })
    }
}

/// Nanoseconds since the epoch now.
#[must_use]
pub fn now_ns() -> i64 {
    let elapsed = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default();
    i64::try_from(elapsed.as_nanos()).unwrap_or(i64::MAX)
}

/// Whole seconds in nanoseconds, for callers building a range.
#[must_use]
pub const fn seconds(s: i64) -> i64 {
    s * NS_PER_SECOND
}
