//! The PostgreSQL implementation of [`JobStore`], over the `jobs` table the Python migrations create.
//!
//! The queries are runtime-checked (no build-time database). Alembic stays the migration authority: nothing here
//! creates or alters a table.

use std::time::Duration;

use agici_config::PostgresSettings;
use chrono::{DateTime, TimeDelta, Utc};
use serde_json::Value;
use sqlx::postgres::{PgConnectOptions, PgPoolOptions};
use sqlx::{AssertSqlSafe, PgPool, Row};
use uuid::Uuid;

use crate::model::{Job, Progress, RUST_CLAIM_FILTER_SQL, Recovered};
use crate::store::{JobStore, StoreError};

/// One pool for the process. Five connections, like the Python engine's default pool: the worker needs a claim, a
/// renewal and a finish at once, and a recovery scan beside them.
///
/// # Errors
/// If the database cannot be reached with these settings.
pub async fn connect(settings: &PostgresSettings) -> Result<PgPool, StoreError> {
    let mut options = PgConnectOptions::new()
        .host(&settings.host)
        .port(settings.port)
        .username(&settings.user)
        .password(settings.password())
        .database(&settings.database);
    if !settings.options.is_empty() {
        options = options.options(
            settings
                .options
                .iter()
                .map(|(k, v)| (k.as_str(), v.as_str())),
        );
    }
    let pool = PgPoolOptions::new()
        .max_connections(5)
        .acquire_timeout(Duration::from_secs(10))
        .connect_with(options)
        .await?;
    Ok(pool)
}

#[derive(Clone, Debug)]
pub struct PgJobStore {
    pool: PgPool,
}

impl PgJobStore {
    #[must_use]
    pub fn new(pool: PgPool) -> Self {
        Self { pool }
    }

    #[must_use]
    pub fn pool(&self) -> &PgPool {
        &self.pool
    }
}

fn plus(at: DateTime<Utc>, by: Duration) -> Result<DateTime<Utc>, StoreError> {
    TimeDelta::from_std(by)
        .ok()
        .and_then(|delta| at.checked_add_signed(delta))
        .ok_or_else(|| StoreError(format!("a lease of {by:?} from {at} is not representable")))
}

impl JobStore for PgJobStore {
    async fn claim_next(
        &self,
        worker_id: &str,
        now: DateTime<Utc>,
        lease: Duration,
        job_types: &[String],
    ) -> Result<Option<Job>, StoreError> {
        let lease_expires_at = plus(now, lease)?;
        // One statement: the sub-select takes the row lock (and skips rows other workers hold), the update marks
        // it running. Two workers can never both hold the same job.
        let claim_sql = format!(
            "UPDATE jobs SET status = 'running', lease_owner = $1, lease_expires_at = $2, \
                 attempt_count = attempt_count + 1, started_at = $3 \
             WHERE id = ( \
                 SELECT id FROM jobs \
                 WHERE status = 'queued' AND available_at <= $3 AND job_type = ANY($4) \
                   AND {RUST_CLAIM_FILTER_SQL} \
                 ORDER BY priority ASC, created_at ASC \
                 FOR UPDATE SKIP LOCKED \
                 LIMIT 1) \
             RETURNING id, job_type, payload, attempt_count, max_attempts"
        );
        let row = sqlx::query(AssertSqlSafe(claim_sql))
            .bind(worker_id)
            .bind(lease_expires_at)
            .bind(now)
            .bind(job_types)
            .fetch_optional(&self.pool)
            .await?;
        row.map(|row| {
            Ok(Job {
                id: row.try_get::<Uuid, _>("id")?,
                job_type: row.try_get::<String, _>("job_type")?,
                payload: row.try_get::<Value, _>("payload")?,
                attempt_count: row.try_get::<i32, _>("attempt_count")?,
                max_attempts: row.try_get::<i32, _>("max_attempts")?,
            })
        })
        .transpose()
        .map_err(|e: sqlx::Error| StoreError::from(e))
    }

    async fn renew_lease(
        &self,
        job_id: Uuid,
        worker_id: &str,
        lease_expires_at: DateTime<Utc>,
    ) -> Result<bool, StoreError> {
        let done = sqlx::query(
            "UPDATE jobs SET lease_expires_at = $3 \
             WHERE id = $1 AND status = 'running' AND lease_owner = $2",
        )
        .bind(job_id)
        .bind(worker_id)
        .bind(lease_expires_at)
        .execute(&self.pool)
        .await?;
        Ok(done.rows_affected() > 0)
    }

    async fn complete(
        &self,
        job_id: Uuid,
        worker_id: &str,
        result: &Value,
        now: DateTime<Utc>,
    ) -> Result<bool, StoreError> {
        let done = sqlx::query(
            "UPDATE jobs SET status = 'succeeded', result = $3, error_code = NULL, error_message = NULL, \
                 finished_at = $4, lease_owner = NULL, lease_expires_at = NULL \
             WHERE id = $1 AND status = 'running' AND lease_owner = $2",
        )
        .bind(job_id)
        .bind(worker_id)
        .bind(result)
        .bind(now)
        .execute(&self.pool)
        .await?;
        Ok(done.rows_affected() > 0)
    }

    async fn fail_or_retry(
        &self,
        job_id: Uuid,
        worker_id: &str,
        error_code: &str,
        error_message: &str,
        now: DateTime<Utc>,
        retry_at: Option<DateTime<Utc>>,
    ) -> Result<bool, StoreError> {
        let (sql, when) = match retry_at {
            None => (
                "UPDATE jobs SET error_code = $3, error_message = $4, lease_owner = NULL, \
                     lease_expires_at = NULL, status = 'failed', finished_at = $5 \
                 WHERE id = $1 AND status = 'running' AND lease_owner = $2",
                now,
            ),
            Some(retry_at) => (
                "UPDATE jobs SET error_code = $3, error_message = $4, lease_owner = NULL, \
                     lease_expires_at = NULL, status = 'queued', available_at = $5 \
                 WHERE id = $1 AND status = 'running' AND lease_owner = $2",
                retry_at,
            ),
        };
        let done = sqlx::query(sql)
            .bind(job_id)
            .bind(worker_id)
            .bind(error_code)
            .bind(error_message)
            .bind(when)
            .execute(&self.pool)
            .await?;
        Ok(done.rows_affected() > 0)
    }

    async fn progress(&self, job_id: Uuid) -> Result<Option<Progress>, StoreError> {
        let row = sqlx::query("SELECT attempt_count, max_attempts FROM jobs WHERE id = $1")
            .bind(job_id)
            .fetch_optional(&self.pool)
            .await?;
        row.map(|row| {
            Ok(Progress {
                attempt_count: row.try_get::<i32, _>("attempt_count")?,
                max_attempts: row.try_get::<i32, _>("max_attempts")?,
            })
        })
        .transpose()
        .map_err(|e: sqlx::Error| StoreError::from(e))
    }

    async fn recover_expired_leases(
        &self,
        now: DateTime<Utc>,
        handled_types: &[String],
        retry_safe_types: &[String],
    ) -> Result<Recovered, StoreError> {
        // "Requeue" means retry-safe with attempts left. Everything else fails closed, with a distinct code for a
        // type that was not retry-safe (it may have had side effects) so an operator can tell them apart.
        let recovery_sql = format!(
            "WITH expired AS ( \
                 SELECT id FROM jobs \
                 WHERE status = 'running' AND lease_expires_at < $1::timestamptz \
                   AND job_type = ANY($3::text[]) AND {RUST_CLAIM_FILTER_SQL} \
                 FOR UPDATE SKIP LOCKED) \
             UPDATE jobs AS j SET \
                 lease_owner = NULL, \
                 lease_expires_at = NULL, \
                 status = CASE WHEN j.job_type = ANY($2::text[]) AND j.attempt_count < j.max_attempts \
                               THEN 'queued' ELSE 'failed' END, \
                 available_at = CASE WHEN j.job_type = ANY($2::text[]) AND j.attempt_count < j.max_attempts \
                                     THEN $1::timestamptz ELSE j.available_at END, \
                 finished_at = CASE WHEN j.job_type = ANY($2::text[]) AND j.attempt_count < j.max_attempts \
                                    THEN j.finished_at ELSE $1::timestamptz END, \
                 error_code = CASE WHEN j.job_type = ANY($2::text[]) AND j.attempt_count < j.max_attempts \
                                       THEN j.error_code \
                                   WHEN j.job_type = ANY($2::text[]) THEN 'LEASE_EXPIRED' \
                                   ELSE 'LEASE_EXPIRED_UNSAFE' END, \
                 error_message = CASE WHEN j.job_type = ANY($2::text[]) AND j.attempt_count < j.max_attempts \
                                          THEN j.error_message \
                                      ELSE 'worker lease expired before the job finished' END \
             FROM expired WHERE j.id = expired.id \
             RETURNING j.status"
        );
        let rows = sqlx::query(AssertSqlSafe(recovery_sql))
            .bind(now)
            .bind(retry_safe_types)
            .bind(handled_types)
            .fetch_all(&self.pool)
            .await?;
        let mut recovered = Recovered::default();
        for row in rows {
            let status: String = row.try_get("status")?;
            if status == "queued" {
                recovered.requeued += 1;
            } else {
                recovered.failed_closed += 1;
            }
        }
        Ok(recovered)
    }
}
