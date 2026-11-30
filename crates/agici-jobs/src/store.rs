//! What the worker needs from storage. The PostgreSQL implementation is in [`crate::pg`]; tests use others.

use std::future::Future;
use std::time::Duration;

use chrono::{DateTime, Utc};
use serde_json::Value;
use uuid::Uuid;

use crate::model::{Job, Progress, Recovered};

/// A storage failure, carried as text so the worker never depends on a driver's error type.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("{0}")]
pub struct StoreError(pub String);

impl From<sqlx::Error> for StoreError {
    fn from(error: sqlx::Error) -> Self {
        Self(error.to_string())
    }
}

/// Every state change a *worker* makes is guarded on `lease_owner`: a worker whose lease was lost (expired and
/// recovered, or requeued elsewhere) cannot overwrite the job's outcome; the guarded statement matches no row and
/// the caller sees `false`.
pub trait JobStore: Send + Sync + 'static {
    /// The best queued, available job of one of `job_types`, now running under a lease with its attempt counted.
    fn claim_next(
        &self,
        worker_id: &str,
        now: DateTime<Utc>,
        lease: Duration,
        job_types: &[String],
    ) -> impl Future<Output = Result<Option<Job>, StoreError>> + Send;

    fn renew_lease(
        &self,
        job_id: Uuid,
        worker_id: &str,
        lease_expires_at: DateTime<Utc>,
    ) -> impl Future<Output = Result<bool, StoreError>> + Send;

    fn complete(
        &self,
        job_id: Uuid,
        worker_id: &str,
        result: &Value,
        now: DateTime<Utc>,
    ) -> impl Future<Output = Result<bool, StoreError>> + Send;

    /// A terminal failure, or, when `retry_at` is given, back to `queued` for a later attempt.
    fn fail_or_retry(
        &self,
        job_id: Uuid,
        worker_id: &str,
        error_code: &str,
        error_message: &str,
        now: DateTime<Utc>,
        retry_at: Option<DateTime<Utc>>,
    ) -> impl Future<Output = Result<bool, StoreError>> + Send;

    fn progress(
        &self,
        job_id: Uuid,
    ) -> impl Future<Output = Result<Option<Progress>, StoreError>> + Send;

    /// Running jobs of `handled_types` whose lease expired: a retry-safe one with attempts left goes back to
    /// `queued` (once per expiry: its lease is cleared); everything else **fails closed** for manual inspection
    /// rather than re-running something with possible external side effects.
    fn recover_expired_leases(
        &self,
        now: DateTime<Utc>,
        handled_types: &[String],
        retry_safe_types: &[String],
    ) -> impl Future<Output = Result<Recovered, StoreError>> + Send;
}
