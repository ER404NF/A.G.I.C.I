//! The Parquet store as Python sees it (ADR-0095): bars travel as JSON text, numbers as decimal strings.

use std::path::Path;

use agici_store::{Bar, ManifestEntry};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use serde_json::{Value, json};

fn bad(message: impl Into<String>) -> PyErr {
    PyValueError::new_err(message.into())
}

fn text(object: &Value, key: &str) -> PyResult<String> {
    object
        .get(key)
        .and_then(Value::as_str)
        .map(str::to_string)
        .ok_or_else(|| bad(format!("{key} must be a string")))
}

fn int(object: &Value, key: &str) -> PyResult<i64> {
    object
        .get(key)
        .and_then(Value::as_i64)
        .ok_or_else(|| bad(format!("{key} must be an integer")))
}

fn optional(object: &Value, key: &str) -> PyResult<Option<String>> {
    match object.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(s)) => Ok(Some(s.clone())),
        Some(_) => Err(bad(format!("{key} must be a string or null"))),
    }
}

fn bar_from_json(o: &Value) -> PyResult<Bar> {
    Ok(Bar {
        instrument_id: text(o, "instrument_id")?,
        provider_id: text(o, "provider_id")?,
        feed_id: text(o, "feed_id")?,
        quality: text(o, "quality")?,
        timeframe_seconds: i32::try_from(int(o, "timeframe_seconds")?)
            .map_err(|_| bad("timeframe_seconds"))?,
        bar_start_ns: int(o, "bar_start_ns")?,
        bar_end_ns: int(o, "bar_end_ns")?,
        open: text(o, "open")?,
        high: text(o, "high")?,
        low: text(o, "low")?,
        close: text(o, "close")?,
        volume: text(o, "volume")?,
        vwap: optional(o, "vwap")?,
        trade_count: match o.get("trade_count") {
            None | Some(Value::Null) => None,
            Some(v) => Some(
                v.as_i64()
                    .ok_or_else(|| bad("trade_count must be an integer or null"))?,
            ),
        },
        adjustment_mode: text(o, "adjustment_mode")?,
        aggregation_origin: text(o, "aggregation_origin")?,
        session_kind: text(o, "session_kind")?,
        revision: i32::try_from(int(o, "revision")?).map_err(|_| bad("revision"))?,
        settlement_state: text(o, "settlement_state")?,
        received_at_ns: int(o, "received_at_ns")?,
        last_observed_at_ns: int(o, "last_observed_at_ns")?,
    })
}

fn bar_to_json(b: &Bar) -> Value {
    json!({
        "instrument_id": b.instrument_id, "provider_id": b.provider_id, "feed_id": b.feed_id,
        "quality": b.quality, "timeframe_seconds": b.timeframe_seconds,
        "bar_start_ns": b.bar_start_ns, "bar_end_ns": b.bar_end_ns,
        "open": b.open, "high": b.high, "low": b.low, "close": b.close, "volume": b.volume,
        "vwap": b.vwap, "trade_count": b.trade_count, "adjustment_mode": b.adjustment_mode,
        "aggregation_origin": b.aggregation_origin, "session_kind": b.session_kind,
        "revision": b.revision, "settlement_state": b.settlement_state,
        "received_at_ns": b.received_at_ns, "last_observed_at_ns": b.last_observed_at_ns,
    })
}

fn entry_to_json(e: &ManifestEntry) -> Value {
    json!({
        "data_kind": e.data_kind, "provider_id": e.provider_id, "feed_id": e.feed_id,
        "timeframe_seconds": e.timeframe_seconds, "partition_path": e.partition_path,
        "file_path": e.file_path, "content_sha256": e.content_sha256, "row_count": e.row_count,
        "min_event_ns": e.min_event_ns, "max_event_ns": e.max_event_ns,
        "schema_version": e.schema_version,
    })
}

/// Publish bars (a JSON array) under `root`; returns the manifest entries as a JSON array.
#[pyfunction]
pub fn store_write(root: &str, bars_json: &str) -> PyResult<String> {
    let value: Value = serde_json::from_str(bars_json).map_err(|e| bad(e.to_string()))?;
    let bars = value
        .as_array()
        .ok_or_else(|| bad("bars must be a JSON array"))?
        .iter()
        .map(bar_from_json)
        .collect::<PyResult<Vec<_>>>()?;
    let entries = agici_store::write_bars(Path::new(root), bars).map_err(|e| bad(e.0))?;
    Ok(Value::Array(entries.iter().map(entry_to_json).collect()).to_string())
}

/// Read one series back; returns the bars as a JSON array.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn store_read(
    root: &str,
    provider_id: &str,
    feed_id: &str,
    timeframe_seconds: i32,
    instrument_id: &str,
    start_ns: i64,
    end_ns: i64,
    adjustment_mode: &str,
) -> PyResult<String> {
    let bars = agici_store::read_bars(
        Path::new(root),
        provider_id,
        feed_id,
        timeframe_seconds,
        instrument_id,
        start_ns,
        end_ns,
        adjustment_mode,
    )
    .map_err(|e| bad(e.0))?;
    Ok(Value::Array(bars.iter().map(bar_to_json).collect()).to_string())
}

/// The bucket and partition directory of a bar, or `None` if the names are unusable.
#[pyfunction]
pub fn store_layout(bar_json: &str) -> PyResult<Option<(String, String)>> {
    let value: Value = serde_json::from_str(bar_json).map_err(|e| bad(e.to_string()))?;
    let bar = bar_from_json(&value)?;
    Ok(agici_store::partition_dir(&bar)
        .zip(agici_store::instrument_bucket(&bar.instrument_id))
        .map(|(dir, bucket)| (bucket, dir)))
}
