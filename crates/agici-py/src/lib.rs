//! The Python face of the Rust crates: the module `agici_native` (ADR-0090).
//!
//! Every function here is a thin conversion layer. The logic lives in the pure-Rust crates, which know
//! nothing about Python.

use pyo3::prelude::*;

mod backfill_job;
mod marketdb;
mod runtime;
mod store;

/// Normalize one publisher timestamp (`news/domain/timestamps.py`), or return `None` when the text is
/// not one the Rust port handles and the Python reference must decide.
///
/// Returns `(utc_micros_since_epoch_or_None, confidence_name, flags)`. `text` must already be
/// stripped the way Python's `str.strip` does it.
#[pyfunction]
#[pyo3(signature = (text, declared_timezone=None, observed_at_micros=None))]
#[allow(clippy::type_complexity)]
fn normalize_timestamp(
    text: &str,
    declared_timezone: Option<&str>,
    observed_at_micros: Option<i64>,
) -> Option<(Option<i64>, &'static str, Vec<&'static str>)> {
    agici_timestamps::normalize(text, declared_timezone, observed_at_micros)
        .map(|n| (n.utc_micros, n.confidence.as_str(), n.flags))
}

/// The Coinbase candle windows of a request as `(start_ns, end_ns, query_start, query_end)`, or `None`.
#[pyfunction]
fn coinbase_plan(
    timeframe_seconds: i64,
    start_ns: i64,
    end_ns: i64,
) -> Option<Vec<(i64, i64, String, String)>> {
    agici_coinbase::plan_chunks(
        start_ns,
        end_ns,
        timeframe_seconds,
        agici_coinbase::MAX_CANDLES,
    )?
    .into_iter()
    .map(|c| {
        let (q0, q1) = agici_coinbase::candle_query(c)?;
        Some((c.start_ns, c.end_ns, q0, q1))
    })
    .collect()
}

/// Map the response bodies of every window to bars, or `None` when Python must decide (ADR-0092).
/// Returns `(bars, rejected)`; a bar is `(start_ns, end_ns, open, high, low, close, volume, provisional)`.
#[pyfunction]
#[allow(clippy::type_complexity)]
fn coinbase_map_bars(
    timeframe_seconds: i64,
    start_ns: i64,
    end_ns: i64,
    now_ns: i64,
    settle_after_seconds: i64,
    bodies: Vec<String>,
) -> Option<(
    Vec<(i64, i64, String, String, String, String, String, bool)>,
    u32,
)> {
    let refs: Vec<&str> = bodies.iter().map(String::as_str).collect();
    let mapped = agici_coinbase::map_bars(
        timeframe_seconds,
        start_ns,
        end_ns,
        now_ns,
        settle_after_seconds,
        &refs,
    )?;
    let bars = mapped
        .bars
        .into_iter()
        .map(|b| {
            (
                b.start_ns,
                b.end_ns,
                b.open,
                b.high,
                b.low,
                b.close,
                b.volume,
                b.provisional,
            )
        })
        .collect();
    Some((bars, mapped.rejected))
}

/// The Coinbase adapter's status classification: `None` below 400, else `(category, message, retry_after)`.
#[pyfunction]
fn coinbase_classify(
    status: u16,
    retry_after_header: Option<&str>,
) -> Option<(&'static str, String, Option<f64>)> {
    agici_coinbase_http::classify_status(status, retry_after_header)
        .map(|e| (e.category.as_str(), e.message, e.retry_after_seconds))
}

type Pairs = Vec<(i64, i64)>;

#[pyfunction]
fn backfill_merge(intervals: Pairs) -> Pairs {
    agici_backfill::merge_intervals(&intervals)
}

#[pyfunction]
fn backfill_subtract(window: (i64, i64), covered: Pairs) -> Pairs {
    agici_backfill::subtract_intervals(window, &covered)
}

#[pyfunction]
fn backfill_missing(window: (i64, i64), covered: Pairs, gaps: Pairs) -> Pairs {
    agici_backfill::missing_intervals(window, &covered, &gaps)
}

/// `(canonical_json, idempotency_key)` of a payload given as JSON text, or `None` when Python must decide.
#[pyfunction]
fn backfill_request(payload_json: &str) -> Option<(String, String)> {
    let value: serde_json::Value = serde_json::from_str(payload_json).ok()?;
    let request = agici_backfill::Request::from_payload(&value)?;
    Some((request.canonical_json(), request.idempotency_key()))
}

/// The canonical JSON of the coalesced requests, or `None` when any payload is not one Rust reads.
#[pyfunction]
fn backfill_coalesce(payloads: Vec<String>) -> Option<Vec<String>> {
    let requests: Option<Vec<agici_backfill::Request>> = payloads
        .iter()
        .map(|p| agici_backfill::Request::from_payload(&serde_json::from_str(p).ok()?))
        .collect();
    Some(
        agici_backfill::coalesce_requests(&requests?)
            .iter()
            .map(agici_backfill::Request::canonical_json)
            .collect(),
    )
}

/// `(interval_or_None, notes)`, or `None` when Python must decide.
#[pyfunction]
#[allow(clippy::type_complexity, clippy::too_many_arguments)]
fn backfill_clamp(
    start_ns: i64,
    end_ns: i64,
    timeframe_seconds: i64,
    has_limits: bool,
    recent_minutes: Option<i64>,
    intraday_days: Option<i64>,
    history_start: Option<String>,
    now_ns: i64,
) -> Option<(Option<(i64, i64)>, Vec<String>)> {
    let limits = agici_backfill::Limits {
        recent_history_restriction_minutes: recent_minutes,
        intraday_history_days: intraday_days,
        history_start,
    };
    let clamped = agici_backfill::clamp_to_provider(
        (start_ns, end_ns),
        timeframe_seconds,
        has_limits.then_some(&limits),
        now_ns,
    )?;
    Some((clamped.interval, clamped.notes))
}

#[pymodule]
fn agici_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(store::store_write, module)?)?;
    module.add_function(wrap_pyfunction!(store::store_read, module)?)?;
    module.add_function(wrap_pyfunction!(store::store_layout, module)?)?;
    module.add_function(wrap_pyfunction!(marketdb::marketdb_run, module)?)?;
    module.add_function(wrap_pyfunction!(backfill_job::backfill_job_run, module)?)?;
    module.add_function(wrap_pyfunction!(marketdb::marketdb_build_id, module)?)?;
    module.add_function(wrap_pyfunction!(runtime::runtime_directory_size, module)?)?;
    module.add_function(wrap_pyfunction!(runtime::runtime_pause_reason, module)?)?;
    module.add_function(wrap_pyfunction!(runtime::runtime_retry_delay, module)?)?;
    module.add_function(wrap_pyfunction!(runtime::runtime_disk_report, module)?)?;
    module.add_function(wrap_pyfunction!(runtime::runtime_lock_key, module)?)?;
    module.add_function(wrap_pyfunction!(runtime::runtime_per_minute, module)?)?;
    module.add_function(wrap_pyfunction!(runtime::runtime_raw_write, module)?)?;
    module.add_function(wrap_pyfunction!(runtime::runtime_budget_run, module)?)?;
    module.add_function(wrap_pyfunction!(backfill_merge, module)?)?;
    module.add_function(wrap_pyfunction!(backfill_subtract, module)?)?;
    module.add_function(wrap_pyfunction!(backfill_missing, module)?)?;
    module.add_function(wrap_pyfunction!(backfill_request, module)?)?;
    module.add_function(wrap_pyfunction!(backfill_coalesce, module)?)?;
    module.add_function(wrap_pyfunction!(backfill_clamp, module)?)?;
    module.add_function(wrap_pyfunction!(normalize_timestamp, module)?)?;
    module.add_function(wrap_pyfunction!(coinbase_plan, module)?)?;
    module.add_function(wrap_pyfunction!(coinbase_map_bars, module)?)?;
    module.add_function(wrap_pyfunction!(coinbase_classify, module)?)?;
    Ok(())
}
