//! Test access to the runtime pieces (ADR-0097): the disk guard, the retry policy, the raw artifact store and the
//! shared rate budget. Nothing in the application calls these; the differential tests do.

use std::path::Path;

use agici_runtime::budget::{Priority, SharedRateBudget, per_minute_for};
use agici_runtime::disk::{backfill_pause_reason, directory_size_bytes};
use agici_runtime::raw::RawArtifactStore;
use agici_runtime::retry::delay_seconds;
use chrono::{DateTime, Utc};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use serde_json::{Value, json};

fn bad(message: impl Into<String>) -> PyErr {
    PyValueError::new_err(message.into())
}

/// Total bytes of the regular files under a directory.
#[pyfunction]
pub fn runtime_directory_size(root: &str) -> u64 {
    directory_size_bytes(Path::new(root))
}

/// The reason a backfill must pause, or `None`.
#[pyfunction]
pub fn runtime_pause_reason(root: &str, max_local_gb: i64) -> PyResult<Option<String>> {
    backfill_pause_reason(Path::new(root), max_local_gb).map_err(bad)
}

/// The wording and level of a disk report for a given usage and cap (in GiB).
#[pyfunction]
pub fn runtime_disk_report(used_bytes: u64, cap_gb: u64) -> (String, String) {
    let report = agici_runtime::disk::DiskReport {
        used_bytes,
        cap_bytes: cap_gb * 1_073_741_824,
    };
    (
        report.describe(),
        format!("{:?}", report.level()).to_uppercase(),
    )
}

/// The advisory-lock key of a name.
#[pyfunction]
pub fn runtime_lock_key(name: &str) -> i64 {
    agici_runtime::budget::lease_key(name)
}

/// The retry delay after a failed attempt.
#[pyfunction]
pub fn runtime_retry_delay(
    attempt: u32,
    base: f64,
    cap: f64,
    rate_limited: bool,
    retry_after: Option<f64>,
) -> f64 {
    delay_seconds(attempt, base, cap, rate_limited, retry_after)
}

/// The application's per-minute budget for a documented limit.
#[pyfunction]
pub fn runtime_per_minute(limit: Option<i64>) -> Option<i64> {
    per_minute_for(limit)
}

/// Store a raw answer; returns `(relative_path, sha256, raw_bytes, stored_bytes, created)`.
#[pyfunction]
pub fn runtime_raw_write(
    root: &str,
    provider_id: &str,
    feed_id: &str,
    day_iso: &str,
    body: &[u8],
) -> PyResult<(String, String, u64, u64, bool)> {
    let day = DateTime::parse_from_rfc3339(day_iso)
        .map_err(|e| bad(e.to_string()))?
        .with_timezone(&Utc);
    let written = RawArtifactStore::new(root)
        .write_rest_bars(provider_id, feed_id, day, body)
        .map_err(|e| bad(e.0))?;
    Ok((
        written.relative_path,
        written.content_sha256,
        written.raw_bytes,
        written.stored_bytes,
        written.created,
    ))
}

fn priority(value: i64) -> PyResult<Priority> {
    Ok(match value {
        0 => Priority::ActiveChartRepair,
        1 => Priority::UserBackfill,
        2 => Priority::WatchlistLatest,
        3 => Priority::BackgroundCompleteness,
        _ => return Err(bad("priority")),
    })
}

async fn budget_script(schema: &str, ops: &[Value]) -> PyResult<Vec<Value>> {
    let mut settings = agici_config::Settings::load().map_err(|e| bad(e.to_string()))?;
    settings.postgres.options = vec![("search_path".into(), format!("{schema},public"))];
    let pool = agici_jobs::pg::connect(&settings.postgres)
        .await
        .map_err(|e| bad(e.to_string()))?;
    let mut results = Vec::new();
    for op in ops {
        let name = op.get("op").and_then(Value::as_str).unwrap_or_default();
        let provider = op
            .get("provider_id")
            .and_then(Value::as_str)
            .ok_or_else(|| bad("provider_id"))?;
        let per_minute = op.get("per_minute").and_then(Value::as_i64).unwrap_or(10);
        let budget = SharedRateBudget::new(pool.clone(), provider, per_minute, 60.0);
        let answer = match (name, budget) {
            (_, Err(_)) => json!({"error": "ValueError"}),
            ("try_acquire", Ok(budget)) => {
                let cost = op.get("cost").and_then(Value::as_i64).unwrap_or(1);
                let prio = priority(op.get("priority").and_then(Value::as_i64).unwrap_or(2))?;
                match budget.try_acquire(cost, prio).await {
                    Ok(wait) => json!(wait),
                    Err(e) => return Err(bad(e.to_string())),
                }
            }
            ("acquire_invalid", Ok(budget)) => {
                let cost = op.get("cost").and_then(Value::as_i64).unwrap_or(1);
                let prio = priority(op.get("priority").and_then(Value::as_i64).unwrap_or(2))?;
                match budget.acquire(cost, prio).await {
                    Ok(()) => json!(0.0),
                    Err(agici_runtime::budget::BudgetError::Invalid(_)) => {
                        json!({"error": "ValueError"})
                    }
                    Err(e) => return Err(bad(e.to_string())),
                }
            }
            ("note_rate_limited", Ok(budget)) => {
                let seconds = op.get("seconds").and_then(Value::as_f64).unwrap_or(0.0);
                budget
                    .note_rate_limited(seconds)
                    .await
                    .map_err(|e| bad(e.to_string()))?;
                Value::Null
            }
            ("remaining", Ok(budget)) => {
                json!(budget.remaining().await.map_err(|e| bad(e.to_string()))?)
            }
            _ => return Err(bad("unknown op")),
        };
        results.push(answer);
    }
    pool.close().await;
    Ok(results)
}

/// Run a script of budget operations in the given schema; answers come back as JSON.
#[pyfunction]
pub fn runtime_budget_run(schema: &str, ops_json: &str) -> PyResult<String> {
    if !schema
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || c == '_')
    {
        return Err(bad("schema name"));
    }
    let value: Value = serde_json::from_str(ops_json).map_err(|e| bad(e.to_string()))?;
    let ops = value
        .as_array()
        .ok_or_else(|| bad("ops must be an array"))?;
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .map_err(|e| bad(e.to_string()))?;
    Ok(Value::Array(runtime.block_on(budget_script(schema, ops))?).to_string())
}
