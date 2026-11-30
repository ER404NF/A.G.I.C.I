//! The worker (M1.15.5, M1.40): a Rust port of `trading_platform.jobs.worker`.
//!
//! One process, one job at a time. Loop: recover expired leases, claim the best available job of a type this
//! worker implements, run its handler (renewing the lease while it runs), record the outcome, repeat; wait one
//! poll interval when idle.
//!
//! Shutdown (M1.40): once a stop is requested no new job is claimed. A running job gets `shutdown_grace` to finish;
//! if it does not, its handler is cancelled and the job is *released*: a retry-safe job goes back to `queued`
//! without waiting for its lease to expire, anything else fails closed with `INTERRUPTED` for manual inspection.
//!
//! Failure policy: a handler error is retried with exponential backoff only if the handler is retry-safe and
//! attempts remain. A job's stored error message is the error's kind and text, never a backtrace.

use std::collections::HashMap;
use std::fmt;
use std::future::Future;
use std::pin::Pin;
use std::sync::Arc;
use std::time::Duration;

use agici_config::WorkerSettings;
use serde_json::Value;
use tokio::task::JoinHandle;
use tracing::{info, warn};
use uuid::Uuid;

use crate::clock::{Clock, plus};
use crate::model::{
    HANDLER_ERROR_CODE, INTERRUPTED_CODE, Job, JobContext, Recovered, UNKNOWN_JOB_TYPE_CODE,
};
use crate::stop::StopSignal;
use crate::store::{JobStore, StoreError};

const MAX_ERROR_MESSAGE_CHARS: usize = 500;

/// What a handler reports when it fails: a kind (an error class, as Python's `type(exc).__name__`) and its text.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct HandlerError {
    pub kind: String,
    pub message: String,
}

impl HandlerError {
    pub fn new(kind: impl Into<String>, message: impl Into<String>) -> Self {
        Self {
            kind: kind.into(),
            message: message.into(),
        }
    }

    /// `Kind: message`, cut to 500 characters (characters, not bytes) like the Python worker.
    #[must_use]
    pub fn stored_message(&self) -> String {
        format!("{}: {}", self.kind, self.message)
            .chars()
            .take(MAX_ERROR_MESSAGE_CHARS)
            .collect()
    }
}

impl fmt::Display for HandlerError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.kind, self.message)
    }
}

pub type HandlerFuture = Pin<Box<dyn Future<Output = Result<Value, HandlerError>> + Send>>;
type HandlerFn = dyn Fn(JobContext) -> HandlerFuture + Send + Sync;

/// A handler and whether re-running its job is safe after a crash or an expired lease (M1.15.3): only a handler
/// declared retry-safe is re-run; anything else fails closed rather than duplicate external side effects.
#[derive(Clone)]
pub struct HandlerSpec {
    handler: Arc<HandlerFn>,
    pub retry_safe: bool,
}

impl HandlerSpec {
    pub fn new<F, Fut>(retry_safe: bool, handler: F) -> Self
    where
        F: Fn(JobContext) -> Fut + Send + Sync + 'static,
        Fut: Future<Output = Result<Value, HandlerError>> + Send + 'static,
    {
        Self {
            handler: Arc::new(move |context| Box::pin(handler(context))),
            retry_safe,
        }
    }
}

impl fmt::Debug for HandlerSpec {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("HandlerSpec")
            .field("retry_safe", &self.retry_safe)
            .finish_non_exhaustive()
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct WorkerConfig {
    pub poll_interval: Duration,
    pub lease: Duration,
    pub shutdown_grace: Duration,
    pub recovery_interval: Duration,
}

impl From<&WorkerSettings> for WorkerConfig {
    fn from(settings: &WorkerSettings) -> Self {
        Self {
            poll_interval: settings.poll_interval,
            lease: settings.lease,
            shutdown_grace: settings.shutdown_grace,
            recovery_interval: settings.recovery_interval,
        }
    }
}

/// 1 s, 2 s, 4 s, ... capped at 60 s: the delay before the next attempt after `attempt_count` attempts have run.
#[must_use]
pub fn backoff_seconds(attempt_count: i32) -> f64 {
    let exponent = u32::try_from((attempt_count - 1).clamp(0, 6)).unwrap_or(0);
    f64::from(1_u32 << exponent).min(60.0)
}

pub struct Worker<S, C> {
    store: Arc<S>,
    clock: Arc<C>,
    config: WorkerConfig,
    handlers: Arc<HashMap<String, HandlerSpec>>,
    worker_id: String,
    /// The types this worker implements: the only ones it claims or recovers.
    job_types: Vec<String>,
    retry_safe_types: Vec<String>,
}

impl<S: JobStore, C: Clock> Worker<S, C> {
    pub fn new(
        store: Arc<S>,
        clock: Arc<C>,
        config: WorkerConfig,
        handlers: HashMap<String, HandlerSpec>,
        worker_id: String,
    ) -> Self {
        let mut job_types: Vec<String> = handlers.keys().cloned().collect();
        job_types.sort();
        let mut retry_safe_types: Vec<String> = handlers
            .iter()
            .filter(|(_, spec)| spec.retry_safe)
            .map(|(name, _)| name.clone())
            .collect();
        retry_safe_types.sort();
        Self {
            store,
            clock,
            config,
            handlers: Arc::new(handlers),
            worker_id,
            job_types,
            retry_safe_types,
        }
    }

    #[must_use]
    pub fn worker_id(&self) -> &str {
        &self.worker_id
    }

    /// Run until a stop is requested. A storage error is logged and retried after one poll interval; it does not
    /// end the worker (a deliberate difference from the Python loop, ADR-0091).
    pub async fn run(&self, stop: StopSignal) {
        info!(worker_id = %self.worker_id, job_types = ?self.job_types, "worker started");
        let mut next_recovery = self.clock.now();
        while !stop.is_set() {
            if self.clock.now() >= next_recovery {
                match self.recover_expired().await {
                    Ok(recovered) if recovered != Recovered::default() => warn!(
                        requeued = recovered.requeued,
                        failed_closed = recovered.failed_closed,
                        "recovered expired job leases"
                    ),
                    Ok(_) => {}
                    Err(error) => warn!(%error, "lease recovery failed; will try again"),
                }
                next_recovery = plus(self.clock.now(), self.config.recovery_interval);
            }
            match self.run_once(&stop).await {
                Ok(true) => continue, // more work may be waiting: do not sleep
                Ok(false) => {}
                Err(error) => {
                    warn!(%error, "worker iteration failed; waiting before the next attempt")
                }
            }
            let mut waiter = stop.clone();
            tokio::select! {
                () = waiter.wait() => {}
                () = tokio::time::sleep(self.config.poll_interval) => {}
            }
        }
        info!(worker_id = %self.worker_id, "worker stopped");
    }

    /// # Errors
    /// If the store fails.
    pub async fn recover_expired(&self) -> Result<Recovered, StoreError> {
        self.store
            .recover_expired_leases(self.clock.now(), &self.job_types, &self.retry_safe_types)
            .await
    }

    /// Claim and fully process at most one job. `true` if a job was claimed. A job-level failure is recorded on
    /// the job and is not an error here; only a storage failure is.
    ///
    /// # Errors
    /// If the store fails.
    pub async fn run_once(&self, stop: &StopSignal) -> Result<bool, StoreError> {
        let claimed = self
            .store
            .claim_next(
                &self.worker_id,
                self.clock.now(),
                self.config.lease,
                &self.job_types,
            )
            .await?;
        let Some(job) = claimed else { return Ok(false) };
        info!(job_id = %job.id, job_type = %job.job_type, worker_id = %self.worker_id, "job claimed");
        self.process(job, stop).await?;
        Ok(true)
    }

    async fn process(&self, job: Job, stop: &StopSignal) -> Result<(), StoreError> {
        let Some(spec) = self.handlers.get(&job.job_type).cloned() else {
            let message = format!("no handler registered for job type '{}'", job.job_type);
            return self
                .finish_failed(job.id, UNKNOWN_JOB_TYPE_CODE, &message, false)
                .await;
        };
        let context = JobContext {
            job_id: job.id.to_string(),
            job_type: job.job_type.clone(),
            payload: job.payload.clone(),
            worker_id: self.worker_id.clone(),
            attempt: job.attempt_count,
        };

        let mut handler_task: JoinHandle<Result<Value, HandlerError>> =
            tokio::spawn((spec.handler)(context));
        let renewal = tokio::spawn(renew_loop(
            Arc::clone(&self.store),
            Arc::clone(&self.clock),
            self.worker_id.clone(),
            job.id,
            self.config.lease,
        ));

        let mut stop = stop.clone();
        let finished = tokio::select! {
            joined = &mut handler_task => Some(joined),
            () = stop.wait() => None,
        };
        let joined = if let Some(joined) = finished {
            joined
        } else {
            // Shutdown requested mid-job: a bounded grace, then release.
            if let Ok(joined) =
                tokio::time::timeout(self.config.shutdown_grace, &mut handler_task).await
            {
                joined
            } else {
                handler_task.abort();
                let _ = handler_task.await;
                renewal.abort();
                let message = "worker shut down while the job was running";
                return self
                    .finish_failed(job.id, INTERRUPTED_CODE, message, spec.retry_safe)
                    .await;
            }
        };
        renewal.abort();

        match joined {
            Ok(Ok(result)) => self.finish_succeeded(job.id, &result).await,
            Ok(Err(error)) => {
                warn!(job_id = %job.id, %error, "job handler failed");
                self.finish_failed(
                    job.id,
                    HANDLER_ERROR_CODE,
                    &error.stored_message(),
                    spec.retry_safe,
                )
                .await
            }
            Err(join_error) => {
                // a panic inside the handler: the same as any other handler failure
                let error = HandlerError::new("Panic", join_error.to_string());
                warn!(job_id = %job.id, %error, "job handler panicked");
                self.finish_failed(
                    job.id,
                    HANDLER_ERROR_CODE,
                    &error.stored_message(),
                    spec.retry_safe,
                )
                .await
            }
        }
    }

    async fn finish_succeeded(&self, job_id: Uuid, result: &Value) -> Result<(), StoreError> {
        let recorded = self
            .store
            .complete(job_id, &self.worker_id, result, self.clock.now())
            .await?;
        if recorded {
            info!(%job_id, "job succeeded");
        } else {
            warn!(%job_id, "job result discarded: lease no longer held");
        }
        Ok(())
    }

    async fn finish_failed(
        &self,
        job_id: Uuid,
        code: &str,
        message: &str,
        retry: bool,
    ) -> Result<(), StoreError> {
        let now = self.clock.now();
        let progress = self.store.progress(job_id).await?;
        let retry_at = progress
            .filter(|p| retry && p.attempt_count < p.max_attempts)
            .map(|p| {
                plus(
                    now,
                    Duration::from_secs_f64(backoff_seconds(p.attempt_count)),
                )
            });
        let recorded = self
            .store
            .fail_or_retry(job_id, &self.worker_id, code, message, now, retry_at)
            .await?;
        if recorded {
            if retry_at.is_some() {
                warn!(%job_id, error_code = code, "job failed, queued to retry");
            } else {
                warn!(%job_id, error_code = code, "job failed");
            }
        }
        Ok(())
    }
}

/// Renew the lease every third of its length while a handler runs. A failed renewal (a dropped connection) does not
/// end renewal for the rest of the job: the next tick tries again, and the lease lapses only if the database stays
/// away for all of it. A renewal that finds the lease gone ends the loop.
async fn renew_loop<S: JobStore, C: Clock>(
    store: Arc<S>,
    clock: Arc<C>,
    worker_id: String,
    job_id: Uuid,
    lease: Duration,
) {
    let interval = lease / 3;
    loop {
        tokio::time::sleep(interval).await;
        match store
            .renew_lease(job_id, &worker_id, plus(clock.now(), lease))
            .await
        {
            Ok(true) => {}
            Ok(false) => {
                warn!(%job_id, "lease lost for running job");
                return;
            }
            Err(error) => warn!(%job_id, %error, "lease renewal failed; will retry"),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backoff_doubles_from_one_second_and_is_capped_at_sixty() {
        let waits: Vec<f64> = (0..9).map(backoff_seconds).collect();
        assert_eq!(waits, [1.0, 1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0]);
        assert!((backoff_seconds(1_000) - 60.0).abs() < f64::EPSILON);
        assert!((backoff_seconds(-5) - 1.0).abs() < f64::EPSILON);
    }

    #[test]
    fn a_stored_error_message_is_cut_to_500_characters_not_bytes() {
        let error = HandlerError::new("ValueError", "é".repeat(600));
        let stored = error.stored_message();
        assert_eq!(stored.chars().count(), 500);
        assert!(stored.starts_with("ValueError: éé"));
    }
}
