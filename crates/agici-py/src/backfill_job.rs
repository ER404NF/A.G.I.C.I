//! Test access to the Rust backfill job (ADR-0097, slice 2.7b): runs one payload against the repository's database in
//! a given schema and a Coinbase-compatible server at a given URL, with the clock fixed. Nothing in the application
//! calls this; the differential test does.

use std::time::Duration;

use agici_backfill_job::{BackfillDeps, execute_backfill_job};
use agici_coinbase_http::CoinbaseClient;
use agici_runtime::budget::SharedRateBudget;
use chrono::{DateTime, Utc};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use serde_json::{Value, json};

fn bad(message: impl Into<String>) -> PyErr {
    PyValueError::new_err(message.into())
}

/// Run one payload; the answer is `{"ok": result}` or `{"error": {"kind": ..., "message": ...}}`.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn backfill_job_run(
    py: Python<'_>,
    schema: &str,
    bars_root: &str,
    raw_root: &str,
    payload_json: &str,
    base_url: &str,
    now_iso: &str,
    clock_ns: i64,
    per_minute: Option<i64>,
) -> PyResult<String> {
    if !schema
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || c == '_')
    {
        return Err(bad("schema name"));
    }
    let payload: Value = serde_json::from_str(payload_json).map_err(|e| bad(e.to_string()))?;
    let now = DateTime::parse_from_rfc3339(now_iso)
        .map_err(|e| bad(e.to_string()))?
        .with_timezone(&Utc);
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .map_err(|e| bad(e.to_string()))?;
    // the GIL is released while the job runs: a test server in the same process needs it to answer
    let answer = py.detach(|| {
        runtime.block_on(async {
            let mut settings = agici_config::Settings::load().map_err(|e| bad(e.to_string()))?;
            settings.postgres.options = vec![("search_path".into(), format!("{schema},public"))];
            let pool = agici_jobs::pg::connect(&settings.postgres)
                .await
                .map_err(|e| bad(e.to_string()))?;
            let client = CoinbaseClient::new(base_url, Duration::from_secs(10))
                .map_err(|e| bad(e.to_string()))?;
            let budget = match per_minute {
                Some(n) => Some(
                    SharedRateBudget::new(pool.clone(), "coinbase_exchange", n, 60.0)
                        .map_err(|e| bad(e.to_string()))?,
                ),
                None => None,
            };
            let mut deps = BackfillDeps::new(
                pool.clone(),
                bars_root.into(),
                raw_root.into(),
                50,
                client,
                budget,
            );
            deps.fixed_clock_ns = Some(clock_ns);
            deps.retry_base_seconds = 0.0;
            let outcome = execute_backfill_job(&payload, &deps, now).await;
            pool.close().await;
            Ok::<Value, PyErr>(match outcome {
                Ok(result) => json!({"ok": result}),
                Err(e) => json!({"error": {"kind": e.kind, "message": e.message}}),
            })
        })
    })?;
    Ok(answer.to_string())
}
