//! Test access to the market-data metadata crate (ADR-0096): runs a scripted list of operations against the
//! repository's database, in a given schema, and returns what each one answered. Nothing in the application calls
//! this; the differential test does, to hold the Rust writes to the Python repository's.

use agici_marketdb::{
    DbError, Gap, RawArtifact, RunOutcome, Series, coverage_intervals, extend_coverage,
    finish_ingest_run, open_gaps, register_files, register_raw_artifact, set_gap_status,
    start_ingest_run,
};
use agici_store::ManifestEntry;
use chrono::{DateTime, Utc};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use serde_json::{Value, json};
use sqlx::PgConnection;
use uuid::Uuid;

fn bad(message: impl Into<String>) -> PyErr {
    PyValueError::new_err(message.into())
}

fn text<'a>(o: &'a Value, key: &str) -> PyResult<&'a str> {
    o.get(key)
        .and_then(Value::as_str)
        .ok_or_else(|| bad(format!("{key} must be a string")))
}

fn maybe_text<'a>(o: &'a Value, key: &str) -> Option<&'a str> {
    o.get(key).and_then(Value::as_str)
}

fn int(o: &Value, key: &str) -> PyResult<i64> {
    o.get(key)
        .and_then(Value::as_i64)
        .ok_or_else(|| bad(format!("{key} must be an integer")))
}

fn maybe_int(o: &Value, key: &str) -> Option<i64> {
    o.get(key).and_then(Value::as_i64)
}

fn int32(o: &Value, key: &str) -> PyResult<i32> {
    i32::try_from(int(o, key)?).map_err(|_| bad(format!("{key} out of range")))
}

fn maybe_int32(o: &Value, key: &str) -> PyResult<Option<i32>> {
    maybe_int(o, key)
        .map(|v| i32::try_from(v).map_err(|_| bad(format!("{key} out of range"))))
        .transpose()
}

fn uuid(o: &Value, key: &str) -> PyResult<Uuid> {
    text(o, key)?
        .parse()
        .map_err(|_| bad(format!("{key} must be a UUID")))
}

fn when(o: &Value, key: &str) -> PyResult<DateTime<Utc>> {
    DateTime::parse_from_rfc3339(text(o, key)?)
        .map(|d| d.with_timezone(&Utc))
        .map_err(|e| bad(format!("{key}: {e}")))
}

fn series<'a>(o: &'a Value) -> PyResult<Series<'a>> {
    Ok(Series {
        instrument_id: uuid(o, "instrument_id")?,
        provider_id: text(o, "provider_id")?,
        feed_id: text(o, "feed_id")?,
        data_kind: text(o, "data_kind")?,
        timeframe_seconds: maybe_int32(o, "timeframe_seconds")?,
        adjustment_mode: maybe_text(o, "adjustment_mode"),
    })
}

fn entry(o: &Value) -> PyResult<ManifestEntry> {
    Ok(ManifestEntry {
        data_kind: text(o, "data_kind")?.to_string(),
        provider_id: text(o, "provider_id")?.to_string(),
        feed_id: text(o, "feed_id")?.to_string(),
        timeframe_seconds: int32(o, "timeframe_seconds")?,
        partition_path: text(o, "partition_path")?.to_string(),
        file_path: text(o, "file_path")?.to_string(),
        content_sha256: text(o, "content_sha256")?.to_string(),
        row_count: usize::try_from(int(o, "row_count")?).map_err(|_| bad("row_count"))?,
        min_event_ns: int(o, "min_event_ns")?,
        max_event_ns: int(o, "max_event_ns")?,
        schema_version: int32(o, "schema_version")?,
    })
}

fn gap_json(g: &Gap) -> Value {
    json!({
        "gap_id": g.gap_id.to_string(), "timeframe_seconds": g.timeframe_seconds,
        "start_ns": g.start_ns, "end_ns": g.end_ns, "reason": g.reason, "status": g.status,
    })
}

/// The kind of an error, as the Python side names it.
fn failure(error: &DbError) -> Value {
    let kind = match error {
        DbError::ManifestConflict(_) => "ManifestConflictError",
        DbError::Invalid(_) => "ValueError",
        DbError::NotFound(_) => "LookupError",
        DbError::Database(_) => "DatabaseError",
    };
    json!({"error": kind})
}

async fn step(
    conn: &mut PgConnection,
    op: &Value,
    results: &[Value],
) -> PyResult<Result<Value, DbError>> {
    let name = text(op, "op")?;
    Ok(match name {
        "register_files" => {
            let entries = op
                .get("entries")
                .and_then(Value::as_array)
                .ok_or_else(|| bad("entries"))?
                .iter()
                .map(entry)
                .collect::<PyResult<Vec<_>>>()?;
            register_files(conn, &entries, text(op, "build_id")?)
                .await
                .map(|n| json!(n))
        }
        "extend_coverage" => extend_coverage(
            conn,
            &series(op)?,
            int(op, "start_ns")?,
            int(op, "end_ns")?,
            text(op, "quality")?,
            when(op, "verified_at")?,
        )
        .await
        .map(|(s, e)| json!([s, e])),
        "coverage_intervals" => coverage_intervals(conn, &series(op)?)
            .await
            .map(|v| json!(v)),
        "open_gaps" => open_gaps(
            conn,
            uuid(op, "instrument_id")?,
            text(op, "provider_id")?,
            text(op, "feed_id")?,
            text(op, "data_kind")?,
        )
        .await
        .map(|gaps| Value::Array(gaps.iter().map(gap_json).collect())),
        "set_gap_status" => set_gap_status(
            conn,
            uuid(op, "gap_id")?,
            text(op, "status")?,
            when(op, "now")?,
            maybe_text(op, "reason"),
        )
        .await
        .map(|()| Value::Null),
        "register_raw_artifact" => {
            let request = op.get("request").cloned().unwrap_or_else(|| json!({}));
            let artifact = RawArtifact {
                kind: text(op, "kind")?,
                provider_id: text(op, "provider_id")?,
                feed_id: text(op, "feed_id")?,
                instrument_id: maybe_text(op, "instrument_id").and_then(|s| s.parse().ok()),
                timeframe_seconds: maybe_int32(op, "timeframe_seconds")?,
                window_start_ns: maybe_int(op, "window_start_ns"),
                window_end_ns: maybe_int(op, "window_end_ns"),
                relative_path: text(op, "relative_path")?,
                content_sha256: text(op, "content_sha256")?,
                raw_bytes: int(op, "raw_bytes")?,
                stored_bytes: int(op, "stored_bytes")?,
                request: &request,
                http_status: maybe_int32(op, "http_status")?,
                created_at: when(op, "created_at")?,
            };
            register_raw_artifact(conn, &artifact)
                .await
                .map(|created| json!(created))
        }
        "start_ingest_run" => start_ingest_run(
            conn,
            text(op, "provider_id")?,
            maybe_text(op, "feed_id"),
            text(op, "data_kind")?,
            maybe_text(op, "instrument_id").and_then(|s| s.parse().ok()),
            maybe_int(op, "requested_start_ns"),
            maybe_int(op, "requested_end_ns"),
            text(op, "normalization_version")?,
            when(op, "now")?,
        )
        .await
        .map(|id| json!(id.to_string())),
        "finish_ingest_run" => {
            let index = usize::try_from(int(op, "run_ref")?).map_err(|_| bad("run_ref"))?;
            let run: Uuid = results
                .get(index)
                .and_then(Value::as_str)
                .and_then(|s| s.parse().ok())
                .ok_or_else(|| bad("run_ref does not point at a started run"))?;
            let outcome = RunOutcome {
                ok: op.get("ok").and_then(Value::as_bool).unwrap_or(false),
                request_count: maybe_int32(op, "request_count")?.unwrap_or(0),
                row_count: maybe_int(op, "row_count").unwrap_or(0),
                warning_count: maybe_int32(op, "warning_count")?.unwrap_or(0),
                error_summary: maybe_text(op, "error_summary"),
            };
            finish_ingest_run(conn, run, when(op, "now")?, &outcome)
                .await
                .map(|()| Value::Null)
        }
        other => return Err(bad(format!("unknown op {other}"))),
    })
}

async fn run(schema: &str, ops: &[Value]) -> PyResult<Vec<Value>> {
    let mut settings = agici_config::Settings::load().map_err(|e| bad(e.to_string()))?;
    settings.postgres.options = vec![("search_path".into(), format!("{schema},public"))];
    let pool = agici_jobs::pg::connect(&settings.postgres)
        .await
        .map_err(|e| bad(e.to_string()))?;
    let mut conn = pool.acquire().await.map_err(|e| bad(e.to_string()))?;
    let mut results: Vec<Value> = Vec::new();
    for op in ops {
        // one transaction per operation, committed on success and rolled back on failure, as the Python script
        // commits (or rolls back) after each call
        let mut tx = sqlx::Connection::begin(&mut *conn)
            .await
            .map_err(|e| bad(e.to_string()))?;
        let answer = match step(&mut tx, op, &results).await? {
            Ok(value) => {
                tx.commit().await.map_err(|e| bad(e.to_string()))?;
                value
            }
            Err(error) => {
                tx.rollback().await.map_err(|e| bad(e.to_string()))?;
                failure(&error)
            }
        };
        results.push(answer);
    }
    Ok(results)
}

/// Run a JSON list of operations in the schema named by `schema` (which must already exist); returns the list of
/// answers as JSON. An operation that fails answers `{"error": "<Python exception name>"}`.
#[pyfunction]
pub fn marketdb_run(schema: &str, ops_json: &str) -> PyResult<String> {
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
    let results = runtime.block_on(run(schema, ops))?;
    Ok(Value::Array(results).to_string())
}

/// The build id of a series build, for the differential test.
#[pyfunction]
pub fn marketdb_build_id(
    provider_id: &str,
    feed_id: &str,
    file_hashes: Vec<String>,
    normalization_version: &str,
    adjustment_mode: &str,
    aggregation_version: &str,
    revision_policy: &str,
) -> String {
    agici_marketdb::market_data_build_id(
        provider_id,
        feed_id,
        &file_hashes,
        normalization_version,
        adjustment_mode,
        aggregation_version,
        revision_policy,
    )
}
