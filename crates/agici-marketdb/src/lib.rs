//! Market-data metadata in PostgreSQL (ADR-0096): a Rust port of the parts of `marketdata/repository.py` and
//! `ingest.py` that the backfill handler writes. Every function takes a connection, so the caller owns the
//! transaction (M4.90: files, coverage and gap changes commit together). Queries are runtime-checked; Alembic stays
//! the schema authority.
#![forbid(unsafe_code)]

use agici_store::ManifestEntry;
use chrono::{DateTime, Utc};
use serde_json::Value;
use sha2::{Digest, Sha256};
use sqlx::{PgConnection, Row};
use uuid::Uuid;

/// What went wrong, in the kinds Python distinguishes.
#[derive(Debug, thiserror::Error)]
pub enum DbError {
    /// A registered file path already exists with different content (`ManifestConflictError`).
    #[error("{0} is already registered differently")]
    ManifestConflict(String),
    /// A caller error (`ValueError`).
    #[error("{0}")]
    Invalid(String),
    /// An unknown row (`LookupError`).
    #[error("{0}")]
    NotFound(String),
    #[error("database error: {0}")]
    Database(#[from] sqlx::Error),
}

/// Timeframe sentinel for kinds without one (a primary key cannot hold NULL).
pub const NOT_APPLICABLE: i32 = -1;

/// A deterministic id of a series build (M4.61): a changed source file or version changes it.
#[must_use]
pub fn market_data_build_id(
    provider_id: &str,
    feed_id: &str,
    file_hashes: &[String],
    normalization_version: &str,
    adjustment_mode: &str,
    aggregation_version: &str,
    revision_policy: &str,
) -> String {
    let mut hashes: Vec<&str> = file_hashes.iter().map(String::as_str).collect();
    hashes.sort_unstable();
    hashes.dedup();
    let mut parts: Vec<&str> = vec![provider_id, feed_id];
    parts.extend(hashes);
    parts.extend([
        normalization_version,
        adjustment_mode,
        aggregation_version,
        revision_policy,
    ]);
    let digest = Sha256::digest(parts.join("\n").as_bytes());
    let hex: String = digest.iter().map(|b| format!("{b:02x}")).collect();
    format!("mdb_{}", &hex[..32])
}

// -- file manifest ----------------------------------------------------------------------------

/// Register published files; returns how many were new. Re-registering an identical file is a no-op, so a retried
/// pipeline cannot double-register.
///
/// # Errors
/// [`DbError::ManifestConflict`] if a path is already registered with a different hash.
pub async fn register_files(
    conn: &mut PgConnection,
    entries: &[ManifestEntry],
    build_id: &str,
) -> Result<u64, DbError> {
    let mut created = 0;
    for entry in entries {
        let existing = sqlx::query(
            "SELECT content_sha256, superseded_at FROM market_data_files WHERE file_path = $1",
        )
        .bind(&entry.file_path)
        .fetch_optional(&mut *conn)
        .await?;
        if let Some(row) = existing {
            let sha: String = row.try_get("content_sha256")?;
            if sha != entry.content_sha256 {
                return Err(DbError::ManifestConflict(entry.file_path.clone()));
            }
            let superseded: Option<DateTime<Utc>> = row.try_get("superseded_at")?;
            if superseded.is_some() {
                sqlx::query(
                    "UPDATE market_data_files SET superseded_at = NULL WHERE file_path = $1",
                )
                .bind(&entry.file_path)
                .execute(&mut *conn)
                .await?;
            }
            continue;
        }
        sqlx::query(
            "INSERT INTO market_data_files (file_id, data_kind, provider_id, feed_id, timeframe_seconds, \
                 partition_path, file_path, content_sha256, row_count, min_event_ns, max_event_ns, \
                 schema_version, build_id) \
             VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)",
        )
        .bind(Uuid::new_v4())
        .bind(&entry.data_kind)
        .bind(&entry.provider_id)
        .bind(&entry.feed_id)
        .bind(entry.timeframe_seconds)
        .bind(&entry.partition_path)
        .bind(&entry.file_path)
        .bind(&entry.content_sha256)
        .bind(i64::try_from(entry.row_count).map_err(|_| DbError::Invalid("row_count".into()))?)
        .bind(entry.min_event_ns)
        .bind(entry.max_event_ns)
        .bind(entry.schema_version)
        .bind(build_id)
        .execute(&mut *conn)
        .await?;
        created += 1;
    }
    Ok(created)
}

// -- coverage ---------------------------------------------------------------------------------

/// The identity of one covered series.
#[derive(Clone, Debug)]
pub struct Series<'a> {
    pub instrument_id: Uuid,
    pub provider_id: &'a str,
    pub feed_id: &'a str,
    pub data_kind: &'a str,
    pub timeframe_seconds: Option<i32>,
    pub adjustment_mode: Option<&'a str>,
}

impl Series<'_> {
    fn timeframe(&self) -> i32 {
        self.timeframe_seconds.unwrap_or(NOT_APPLICABLE)
    }
    fn adjustment(&self) -> &str {
        self.adjustment_mode.unwrap_or("")
    }
}

/// Add `[start_ns, end_ns)` to the series' coverage, merging every interval it touches; returns the merged interval.
/// Coverage does not mean complete: the gap table stays authoritative for known holes.
///
/// # Errors
/// [`DbError::Invalid`] for an empty range.
pub async fn extend_coverage(
    conn: &mut PgConnection,
    series: &Series<'_>,
    start_ns: i64,
    end_ns: i64,
    quality: &str,
    verified_at: DateTime<Utc>,
) -> Result<(i64, i64), DbError> {
    if start_ns >= end_ns {
        return Err(DbError::Invalid("coverage range must be non-empty".into()));
    }
    let key = "instrument_id = $1 AND provider_id = $2 AND feed_id = $3 AND data_kind = $4 \
               AND timeframe_seconds = $5 AND adjustment_mode = $6";
    let touching = sqlx::query(sqlx::AssertSqlSafe(format!(
        "SELECT coverage_start_ns, coverage_end_ns FROM market_data_coverage \
         WHERE {key} AND coverage_start_ns <= $7 AND coverage_end_ns >= $8"
    )))
    .bind(series.instrument_id)
    .bind(series.provider_id)
    .bind(series.feed_id)
    .bind(series.data_kind)
    .bind(series.timeframe())
    .bind(series.adjustment())
    .bind(end_ns)
    .bind(start_ns)
    .fetch_all(&mut *conn)
    .await?;
    let mut merged_start = start_ns;
    let mut merged_end = end_ns;
    for row in &touching {
        merged_start = merged_start.min(row.try_get("coverage_start_ns")?);
        merged_end = merged_end.max(row.try_get("coverage_end_ns")?);
        let old_start: i64 = row.try_get("coverage_start_ns")?;
        sqlx::query(sqlx::AssertSqlSafe(format!(
            "DELETE FROM market_data_coverage WHERE {key} AND coverage_start_ns = $7"
        )))
        .bind(series.instrument_id)
        .bind(series.provider_id)
        .bind(series.feed_id)
        .bind(series.data_kind)
        .bind(series.timeframe())
        .bind(series.adjustment())
        .bind(old_start)
        .execute(&mut *conn)
        .await?;
    }
    sqlx::query(
        "INSERT INTO market_data_coverage (instrument_id, provider_id, feed_id, data_kind, timeframe_seconds, \
             adjustment_mode, coverage_start_ns, coverage_end_ns, quality, verified_at) \
         VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
    )
    .bind(series.instrument_id)
    .bind(series.provider_id)
    .bind(series.feed_id)
    .bind(series.data_kind)
    .bind(series.timeframe())
    .bind(series.adjustment())
    .bind(merged_start)
    .bind(merged_end)
    .bind(quality)
    .bind(verified_at)
    .execute(&mut *conn)
    .await?;
    Ok((merged_start, merged_end))
}

/// The series' covered intervals, ordered by start.
///
/// # Errors
/// On a database failure.
pub async fn coverage_intervals(
    conn: &mut PgConnection,
    series: &Series<'_>,
) -> Result<Vec<(i64, i64)>, DbError> {
    let rows = sqlx::query(
        "SELECT coverage_start_ns, coverage_end_ns FROM market_data_coverage \
         WHERE instrument_id = $1 AND provider_id = $2 AND feed_id = $3 AND data_kind = $4 \
           AND timeframe_seconds = $5 AND adjustment_mode = $6 \
         ORDER BY coverage_start_ns",
    )
    .bind(series.instrument_id)
    .bind(series.provider_id)
    .bind(series.feed_id)
    .bind(series.data_kind)
    .bind(series.timeframe())
    .bind(series.adjustment())
    .fetch_all(&mut *conn)
    .await?;
    rows.iter()
        .map(|r| {
            Ok((
                r.try_get("coverage_start_ns")?,
                r.try_get("coverage_end_ns")?,
            ))
        })
        .collect()
}

// -- gaps -------------------------------------------------------------------------------------

/// A known gap, as the planner and the closer read it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Gap {
    pub gap_id: Uuid,
    pub timeframe_seconds: i32,
    pub start_ns: i64,
    pub end_ns: i64,
    pub reason: String,
    pub status: String,
}

const OPEN_STATUSES: [&str; 3] = ["OPEN", "WAITING_PROVIDER_WINDOW", "REPAIRING"];

/// The unfinished gaps (OPEN, WAITING_PROVIDER_WINDOW, REPAIRING) of one series, ordered by start.
///
/// # Errors
/// On a database failure.
pub async fn open_gaps(
    conn: &mut PgConnection,
    instrument_id: Uuid,
    provider_id: &str,
    feed_id: &str,
    data_kind: &str,
) -> Result<Vec<Gap>, DbError> {
    let rows = sqlx::query(
        "SELECT gap_id, timeframe_seconds, start_ns, end_ns, reason, status FROM market_data_gaps \
         WHERE instrument_id = $1 AND provider_id = $2 AND feed_id = $3 AND data_kind = $4 \
           AND status = ANY($5) ORDER BY start_ns",
    )
    .bind(instrument_id)
    .bind(provider_id)
    .bind(feed_id)
    .bind(data_kind)
    .bind(&OPEN_STATUSES[..])
    .fetch_all(&mut *conn)
    .await?;
    rows.iter()
        .map(|r| {
            Ok(Gap {
                gap_id: r.try_get("gap_id")?,
                timeframe_seconds: r.try_get("timeframe_seconds")?,
                start_ns: r.try_get("start_ns")?,
                end_ns: r.try_get("end_ns")?,
                reason: r.try_get("reason")?,
                status: r.try_get("status")?,
            })
        })
        .collect()
}

/// Move a gap to `status`. A resolved gap is not reopened; RESOLVED and UNRESOLVABLE stamp `resolved_at`.
///
/// # Errors
/// [`DbError::NotFound`] for an unknown gap, [`DbError::Invalid`] when reopening a resolved one.
pub async fn set_gap_status(
    conn: &mut PgConnection,
    gap_id: Uuid,
    status: &str,
    now: DateTime<Utc>,
    reason: Option<&str>,
) -> Result<(), DbError> {
    let current: Option<String> =
        sqlx::query_scalar("SELECT status FROM market_data_gaps WHERE gap_id = $1")
            .bind(gap_id)
            .fetch_optional(&mut *conn)
            .await?;
    let Some(current) = current else {
        return Err(DbError::NotFound(format!("unknown gap {gap_id}")));
    };
    if current == "RESOLVED" && status != "RESOLVED" {
        return Err(DbError::Invalid(
            "a resolved gap is not reopened; detect a new one instead".into(),
        ));
    }
    let finished = matches!(status, "RESOLVED" | "UNRESOLVABLE");
    sqlx::query(
        "UPDATE market_data_gaps SET status = $2, last_attempt_at = $3, \
             reason = COALESCE($4, reason), \
             resolved_at = CASE WHEN $5 THEN $3 ELSE resolved_at END \
         WHERE gap_id = $1",
    )
    .bind(gap_id)
    .bind(status)
    .bind(now)
    .bind(reason)
    .bind(finished)
    .execute(&mut *conn)
    .await?;
    Ok(())
}

// -- raw artifacts ----------------------------------------------------------------------------

/// One stored provider answer.
#[derive(Clone, Debug)]
pub struct RawArtifact<'a> {
    pub kind: &'a str,
    pub provider_id: &'a str,
    pub feed_id: &'a str,
    pub instrument_id: Option<Uuid>,
    pub timeframe_seconds: Option<i32>,
    pub window_start_ns: Option<i64>,
    pub window_end_ns: Option<i64>,
    pub relative_path: &'a str,
    pub content_sha256: &'a str,
    pub raw_bytes: i64,
    pub stored_bytes: i64,
    pub request: &'a Value,
    pub http_status: Option<i32>,
    pub created_at: DateTime<Utc>,
}

/// Record one stored answer; `false` when the same file is already registered (a repeated answer is one artifact).
///
/// # Errors
/// On a database failure (including the table's own checks).
pub async fn register_raw_artifact(
    conn: &mut PgConnection,
    artifact: &RawArtifact<'_>,
) -> Result<bool, DbError> {
    let done = sqlx::query(
        "INSERT INTO market_data_raw_artifacts (artifact_id, kind, provider_id, feed_id, instrument_id, \
             timeframe_seconds, window_start_ns, window_end_ns, relative_path, content_sha256, raw_bytes, \
             stored_bytes, request, http_status, created_at) \
         VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15) \
         ON CONFLICT (relative_path) DO NOTHING",
    )
    .bind(Uuid::new_v4())
    .bind(artifact.kind)
    .bind(artifact.provider_id)
    .bind(artifact.feed_id)
    .bind(artifact.instrument_id)
    .bind(artifact.timeframe_seconds)
    .bind(artifact.window_start_ns)
    .bind(artifact.window_end_ns)
    .bind(artifact.relative_path)
    .bind(artifact.content_sha256)
    .bind(artifact.raw_bytes)
    .bind(artifact.stored_bytes)
    .bind(artifact.request)
    .bind(artifact.http_status)
    .bind(artifact.created_at)
    .execute(&mut *conn)
    .await?;
    Ok(done.rows_affected() > 0)
}

// -- ingest runs ------------------------------------------------------------------------------

/// Start an ingest run (status RUNNING); returns its id.
///
/// # Errors
/// On a database failure.
#[allow(clippy::too_many_arguments)]
pub async fn start_ingest_run(
    conn: &mut PgConnection,
    provider_id: &str,
    feed_id: Option<&str>,
    data_kind: &str,
    instrument_id: Option<Uuid>,
    requested_start_ns: Option<i64>,
    requested_end_ns: Option<i64>,
    normalization_version: &str,
    now: DateTime<Utc>,
) -> Result<Uuid, DbError> {
    let id = Uuid::new_v4();
    sqlx::query(
        "INSERT INTO market_data_ingest_runs (ingest_run_id, provider_id, feed_id, data_kind, instrument_id, \
             requested_start_ns, requested_end_ns, started_at, status, request_count, row_count, warning_count, \
             normalization_version) \
         VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 'RUNNING', 0, 0, 0, $9)",
    )
    .bind(id)
    .bind(provider_id)
    .bind(feed_id)
    .bind(data_kind)
    .bind(instrument_id)
    .bind(requested_start_ns)
    .bind(requested_end_ns)
    .bind(now)
    .bind(normalization_version)
    .execute(&mut *conn)
    .await?;
    Ok(id)
}

/// How an ingest run ended.
#[derive(Clone, Debug, Default)]
pub struct RunOutcome<'a> {
    pub ok: bool,
    pub request_count: i32,
    pub row_count: i64,
    pub warning_count: i32,
    pub error_summary: Option<&'a str>,
}

/// Finish an ingest run. The error summary is cut to 500 characters.
///
/// # Errors
/// [`DbError::NotFound`] for an unknown run.
pub async fn finish_ingest_run(
    conn: &mut PgConnection,
    run_id: Uuid,
    now: DateTime<Utc>,
    outcome: &RunOutcome<'_>,
) -> Result<(), DbError> {
    let summary: Option<String> = outcome
        .error_summary
        .filter(|s| !s.is_empty())
        .map(|s| s.chars().take(500).collect());
    let done = sqlx::query(
        "UPDATE market_data_ingest_runs SET completed_at = $2, status = $3, request_count = $4, row_count = $5, \
             warning_count = $6, error_summary = $7 WHERE ingest_run_id = $1",
    )
    .bind(run_id)
    .bind(now)
    .bind(if outcome.ok { "SUCCEEDED" } else { "FAILED" })
    .bind(outcome.request_count)
    .bind(outcome.row_count)
    .bind(outcome.warning_count)
    .bind(summary)
    .execute(&mut *conn)
    .await?;
    if done.rows_affected() == 0 {
        return Err(DbError::NotFound(format!("unknown ingest run {run_id}")));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::market_data_build_id;

    #[test]
    fn the_build_id_ignores_hash_order_and_duplicates() {
        let a = market_data_build_id(
            "p",
            "f",
            &["b".into(), "a".into(), "a".into()],
            "1",
            "RAW",
            "1",
            "highest-revision",
        );
        let b = market_data_build_id(
            "p",
            "f",
            &["a".into(), "b".into()],
            "1",
            "RAW",
            "1",
            "highest-revision",
        );
        assert_eq!(a, b);
        assert!(a.starts_with("mdb_") && a.len() == 36);
    }
}
