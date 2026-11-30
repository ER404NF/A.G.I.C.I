//! The worker loop against a real PostgreSQL (M1.15.5, M1.40): the Rust counterpart of the worker tests in
//! `apps/api/tests/integration/test_jobs_postgres.py`.

mod common;

use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Duration;

use agici_jobs::clock::{Clock, FrozenClock, SystemClock};
use agici_jobs::handlers::{SELF_TEST_JOB_TYPE, default_handlers};
use agici_jobs::model::{INTERRUPTED_CODE, Job, Progress, Recovered};
use agici_jobs::pg::PgJobStore;
use agici_jobs::stop::stop_pair;
use agici_jobs::store::{JobStore, StoreError};
use agici_jobs::worker::{HandlerError, HandlerSpec, Worker, WorkerConfig};
use chrono::{DateTime, TimeDelta, TimeZone, Utc};
use common::{NewJob, TestDb, row, wait_for_status};
use serde_json::{Value, json};
use sqlx::PgPool;
use uuid::Uuid;

fn t0() -> DateTime<Utc> {
    Utc.with_ymd_and_hms(2026, 3, 1, 12, 0, 0).unwrap()
}

fn config() -> WorkerConfig {
    WorkerConfig {
        poll_interval: Duration::from_millis(50),
        lease: Duration::from_secs(60),
        shutdown_grace: Duration::from_secs(5),
        recovery_interval: Duration::from_secs(30),
    }
}

fn worker<S: JobStore, C: Clock>(
    store: S,
    clock: Arc<C>,
    config: WorkerConfig,
    handlers: Vec<(&str, HandlerSpec)>,
) -> Worker<S, C> {
    let handlers = handlers
        .into_iter()
        .map(|(name, spec)| (name.to_string(), spec))
        .collect();
    Worker::new(
        Arc::new(store),
        clock,
        config,
        handlers,
        "test-worker".to_string(),
    )
}

fn failing(retry_safe: bool) -> HandlerSpec {
    HandlerSpec::new(retry_safe, |_| async {
        Err(HandlerError::new("RuntimeError", "boom"))
    })
}

fn sleeping(seconds: f64, retry_safe: bool) -> HandlerSpec {
    HandlerSpec::new(retry_safe, move |_| async move {
        tokio::time::sleep(Duration::from_secs_f64(seconds)).await;
        Ok(json!({"slept": seconds}))
    })
}

/// A store that fails on purpose, a given number of times, then behaves.
struct FlakyStore {
    inner: PgJobStore,
    claim_failures: AtomicUsize,
    renew_failures: AtomicUsize,
}

impl FlakyStore {
    fn new(pool: &PgPool, claim_failures: usize, renew_failures: usize) -> Self {
        Self {
            inner: PgJobStore::new(pool.clone()),
            claim_failures: AtomicUsize::new(claim_failures),
            renew_failures: AtomicUsize::new(renew_failures),
        }
    }

    fn should_fail(counter: &AtomicUsize) -> bool {
        loop {
            let remaining = counter.load(Ordering::SeqCst);
            if remaining == 0 {
                return false;
            }
            let swapped = counter.compare_exchange(
                remaining,
                remaining - 1,
                Ordering::SeqCst,
                Ordering::SeqCst,
            );
            if swapped.is_ok() {
                return true;
            }
        }
    }
}

impl JobStore for FlakyStore {
    async fn claim_next(
        &self,
        worker_id: &str,
        now: DateTime<Utc>,
        lease: Duration,
        job_types: &[String],
    ) -> Result<Option<Job>, StoreError> {
        if Self::should_fail(&self.claim_failures) {
            return Err(StoreError("connection dropped".into()));
        }
        self.inner
            .claim_next(worker_id, now, lease, job_types)
            .await
    }

    async fn renew_lease(
        &self,
        job_id: Uuid,
        worker_id: &str,
        lease_expires_at: DateTime<Utc>,
    ) -> Result<bool, StoreError> {
        if Self::should_fail(&self.renew_failures) {
            return Err(StoreError("connection dropped".into()));
        }
        self.inner
            .renew_lease(job_id, worker_id, lease_expires_at)
            .await
    }

    async fn complete(
        &self,
        job_id: Uuid,
        worker_id: &str,
        result: &Value,
        now: DateTime<Utc>,
    ) -> Result<bool, StoreError> {
        self.inner.complete(job_id, worker_id, result, now).await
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
        self.inner
            .fail_or_retry(job_id, worker_id, error_code, error_message, now, retry_at)
            .await
    }

    async fn progress(&self, job_id: Uuid) -> Result<Option<Progress>, StoreError> {
        self.inner.progress(job_id).await
    }

    async fn recover_expired_leases(
        &self,
        now: DateTime<Utc>,
        handled_types: &[String],
        retry_safe_types: &[String],
    ) -> Result<Recovered, StoreError> {
        self.inner
            .recover_expired_leases(now, handled_types, retry_safe_types)
            .await
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_self_test_job_round_trips_through_the_worker() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let clock = Arc::new(SystemClock);
    let id = NewJob::new(SELF_TEST_JOB_TYPE, clock.now())
        .payload(json!({"message": "hello-worker"}))
        .insert(&db.pool)
        .await;
    let (_handle, stop) = stop_pair();
    let w = Worker::new(
        Arc::new(PgJobStore::new(db.pool.clone())),
        clock,
        config(),
        default_handlers(),
        "rust-worker".into(),
    );

    assert!(w.run_once(&stop).await.unwrap());

    let done = row(&db.pool, id).await;
    assert_eq!(done.status, "succeeded");
    assert_eq!(
        done.result,
        Some(json!({"echo": "hello-worker", "worker_id": "rust-worker"}))
    );
    assert_eq!(done.attempt_count, 1);
    assert!(done.error_code.is_none() && done.lease_owner.is_none() && done.finished_at.is_some());
    assert!(!w.run_once(&stop).await.unwrap(), "nothing left to claim");
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_bad_self_test_payload_is_a_handler_error_with_pythons_message() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let clock = Arc::new(SystemClock);
    let id = NewJob::new(SELF_TEST_JOB_TYPE, clock.now())
        .payload(json!({"nope": 1}))
        .insert(&db.pool)
        .await;
    let (_handle, stop) = stop_pair();
    let w = Worker::new(
        Arc::new(PgJobStore::new(db.pool.clone())),
        clock,
        config(),
        default_handlers(),
        "w".into(),
    );
    w.run_once(&stop).await.unwrap();

    let failed = row(&db.pool, id).await;
    assert_eq!(
        failed.status, "queued",
        "the self-test handler is retry-safe and attempts remain"
    );
    assert_eq!(failed.error_code.as_deref(), Some("HANDLER_ERROR"));
    assert_eq!(
        failed.error_message.as_deref(),
        Some("ValueError: system.self_test payload requires a string 'message'")
    );
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_retry_safe_handler_error_backs_off_then_fails_when_attempts_run_out() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let clock = Arc::new(FrozenClock::new(t0()));
    let id = NewJob::new("t.job", t0())
        .max_attempts(3)
        .insert(&db.pool)
        .await;
    let (_handle, stop) = stop_pair();
    let w = worker(
        PgJobStore::new(db.pool.clone()),
        clock.clone(),
        config(),
        vec![("t.job", failing(true))],
    );

    assert!(w.run_once(&stop).await.unwrap());
    let first = row(&db.pool, id).await;
    assert_eq!((first.status.as_str(), first.attempt_count), ("queued", 1));
    assert_eq!(
        first.available_at,
        t0() + TimeDelta::seconds(1),
        "1 s backoff"
    );
    assert_eq!(first.error_code.as_deref(), Some("HANDLER_ERROR"));
    assert_eq!(first.error_message.as_deref(), Some("RuntimeError: boom"));
    assert!(
        !w.run_once(&stop).await.unwrap(),
        "not available until the backoff has passed"
    );

    clock.advance(Duration::from_secs(1));
    assert!(w.run_once(&stop).await.unwrap());
    let second = row(&db.pool, id).await;
    assert_eq!(
        (second.status.as_str(), second.attempt_count),
        ("queued", 2)
    );
    assert_eq!(
        second.available_at,
        t0() + TimeDelta::seconds(3),
        "2 s backoff"
    );

    clock.advance(Duration::from_secs(2));
    assert!(w.run_once(&stop).await.unwrap());
    let last = row(&db.pool, id).await;
    assert_eq!((last.status.as_str(), last.attempt_count), ("failed", 3));
    assert!(last.finished_at.is_some());
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_handler_error_is_terminal_when_the_handler_is_not_retry_safe() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let clock = Arc::new(FrozenClock::new(t0()));
    let id = NewJob::new("t.job", t0())
        .max_attempts(5)
        .insert(&db.pool)
        .await;
    let (_handle, stop) = stop_pair();
    let w = worker(
        PgJobStore::new(db.pool.clone()),
        clock,
        config(),
        vec![("t.job", failing(false))],
    );
    w.run_once(&stop).await.unwrap();
    let job = row(&db.pool, id).await;
    assert_eq!((job.status.as_str(), job.attempt_count), ("failed", 1));
    assert_eq!(job.error_code.as_deref(), Some("HANDLER_ERROR"));
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_lease_is_renewed_while_a_long_handler_runs() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let clock = Arc::new(SystemClock);
    let id = NewJob::new("t.job", clock.now()).insert(&db.pool).await;
    let cfg = WorkerConfig {
        lease: Duration::from_millis(300),
        ..config()
    }; // a renewal every 100 ms
    let (_handle, stop) = stop_pair();
    let w = Arc::new(worker(
        PgJobStore::new(db.pool.clone()),
        clock,
        cfg,
        vec![("t.job", sleeping(0.6, true))],
    ));
    let running = tokio::spawn({
        let w = w.clone();
        async move { w.run_once(&stop).await }
    });

    assert!(
        wait_for_status(&db.pool, id, "running").await,
        "the job started"
    );
    let first = row(&db.pool, id)
        .await
        .lease_expires_at
        .expect("claim sets the initial lease");
    let mut later = None;
    for _ in 0..40 {
        tokio::time::sleep(Duration::from_millis(20)).await;
        let current = row(&db.pool, id).await.lease_expires_at;
        if current.is_some_and(|expires| expires > first) {
            later = current;
            break;
        }
    }
    running.await.unwrap().unwrap();

    assert!(later.is_some(), "{first:?} was never renewed");
    assert_eq!(row(&db.pool, id).await.status, "succeeded");
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_failed_renewal_does_not_end_renewal() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let clock = Arc::new(SystemClock);
    let id = NewJob::new("t.job", clock.now()).insert(&db.pool).await;
    let cfg = WorkerConfig {
        lease: Duration::from_millis(300),
        ..config()
    };
    let (_handle, stop) = stop_pair();
    let w = Arc::new(worker(
        FlakyStore::new(&db.pool, 0, 1), // the first renewal fails, as a dropped connection would
        clock,
        cfg,
        vec![("t.job", sleeping(0.8, true))],
    ));
    let running = tokio::spawn({
        let w = w.clone();
        async move { w.run_once(&stop).await }
    });

    assert!(
        wait_for_status(&db.pool, id, "running").await,
        "the job started"
    );
    let first = row(&db.pool, id)
        .await
        .lease_expires_at
        .expect("claim sets the initial lease");
    let mut later = None;
    for _ in 0..40 {
        tokio::time::sleep(Duration::from_millis(20)).await;
        let current = row(&db.pool, id).await.lease_expires_at;
        if current.is_some_and(|expires| expires > first) {
            later = current;
            break;
        }
    }
    running.await.unwrap().unwrap();

    assert!(
        later.is_some(),
        "renewal did not continue after one failure"
    );
    assert_eq!(row(&db.pool, id).await.status, "succeeded");
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn interrupting_a_retry_safe_job_releases_it_back_to_the_queue() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let clock = Arc::new(SystemClock);
    let id = NewJob::new("t.job", clock.now()).insert(&db.pool).await;
    let cfg = WorkerConfig {
        shutdown_grace: Duration::from_millis(200),
        ..config()
    };
    let (handle, stop) = stop_pair();
    let w = Arc::new(worker(
        PgJobStore::new(db.pool.clone()),
        clock,
        cfg,
        vec![("t.job", sleeping(30.0, true))],
    ));
    let running = tokio::spawn({
        let w = w.clone();
        async move { w.run_once(&stop).await }
    });

    assert!(
        wait_for_status(&db.pool, id, "running").await,
        "the job started"
    );
    let asked = std::time::Instant::now();
    handle.trigger();
    running.await.unwrap().unwrap();
    assert!(
        asked.elapsed() < Duration::from_secs(3),
        "released after the grace, not after the handler"
    );

    let released = row(&db.pool, id).await;
    assert_eq!(
        (released.status.as_str(), released.attempt_count),
        ("queued", 1)
    );
    assert_eq!(released.error_code.as_deref(), Some(INTERRUPTED_CODE));
    assert!(released.lease_owner.is_none() && released.lease_expires_at.is_none());
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn interrupting_a_non_retry_safe_job_fails_it_closed() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let clock = Arc::new(SystemClock);
    let id = NewJob::new("t.job", clock.now()).insert(&db.pool).await;
    let cfg = WorkerConfig {
        shutdown_grace: Duration::from_millis(200),
        ..config()
    };
    let (handle, stop) = stop_pair();
    let w = Arc::new(worker(
        PgJobStore::new(db.pool.clone()),
        clock,
        cfg,
        vec![("t.job", sleeping(30.0, false))],
    ));
    let running = tokio::spawn({
        let w = w.clone();
        async move { w.run_once(&stop).await }
    });
    assert!(wait_for_status(&db.pool, id, "running").await);
    handle.trigger();
    running.await.unwrap().unwrap();

    let failed = row(&db.pool, id).await;
    assert_eq!(failed.status, "failed");
    assert_eq!(failed.error_code.as_deref(), Some(INTERRUPTED_CODE));
    assert!(failed.finished_at.is_some());
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_job_that_finishes_within_the_grace_period_completes_normally() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let clock = Arc::new(SystemClock);
    let id = NewJob::new("t.job", clock.now()).insert(&db.pool).await;
    let (handle, stop) = stop_pair();
    let w = Arc::new(worker(
        PgJobStore::new(db.pool.clone()),
        clock,
        config(), // five seconds of grace
        vec![("t.job", sleeping(0.3, false))],
    ));
    let running = tokio::spawn({
        let w = w.clone();
        async move { w.run_once(&stop).await }
    });
    assert!(wait_for_status(&db.pool, id, "running").await);
    handle.trigger();
    running.await.unwrap().unwrap();
    assert_eq!(row(&db.pool, id).await.status, "succeeded");
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_run_loop_drains_the_queue_and_stops_claiming_after_stop() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let clock = Arc::new(SystemClock);
    let mut ids = Vec::new();
    for n in 0..3 {
        ids.push(
            NewJob::new(SELF_TEST_JOB_TYPE, clock.now())
                .payload(json!({"message": format!("job-{n}")}))
                .insert(&db.pool)
                .await,
        );
    }
    let (handle, stop) = stop_pair();
    let w = Arc::new(Worker::new(
        Arc::new(PgJobStore::new(db.pool.clone())),
        clock.clone(),
        config(),
        default_handlers(),
        "loop-worker".into(),
    ));
    let running = tokio::spawn({
        let w = w.clone();
        async move { w.run(stop).await }
    });

    for id in &ids {
        assert!(
            wait_for_status(&db.pool, *id, "succeeded").await,
            "{id} drained"
        );
    }
    handle.trigger();
    tokio::time::timeout(Duration::from_secs(3), running)
        .await
        .expect("the loop stops promptly")
        .unwrap();

    let late = NewJob::new(SELF_TEST_JOB_TYPE, clock.now())
        .insert(&db.pool)
        .await;
    tokio::time::sleep(Duration::from_millis(200)).await;
    assert_eq!(
        row(&db.pool, late).await.status,
        "queued",
        "nothing is claimed after stop"
    );
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn recovery_requeues_only_retry_safe_expired_jobs() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let clock = Arc::new(FrozenClock::new(t0()));
    let safe = NewJob::new("t.safe", t0()).insert(&db.pool).await;
    let risky = NewJob::new("t.risky", t0()).insert(&db.pool).await;
    let store = PgJobStore::new(db.pool.clone());
    let w = worker(
        store.clone(),
        clock.clone(),
        config(),
        vec![("t.safe", failing(true)), ("t.risky", failing(false))],
    );
    // a worker that took both and died
    let both = vec!["t.safe".to_string(), "t.risky".to_string()];
    store
        .claim_next("dead", t0(), Duration::from_secs(60), &both)
        .await
        .unwrap()
        .unwrap();
    store
        .claim_next("dead", t0(), Duration::from_secs(60), &both)
        .await
        .unwrap()
        .unwrap();

    clock.advance(Duration::from_secs(61));
    let recovered = w.recover_expired().await.unwrap();
    assert_eq!(
        recovered,
        Recovered {
            requeued: 1,
            failed_closed: 1
        }
    );
    assert_eq!(row(&db.pool, safe).await.status, "queued");
    assert_eq!(row(&db.pool, risky).await.status, "failed");
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_run_loop_survives_a_failing_store() {
    // ADR-0091, a deliberate difference from the Python loop: a database that drops its connections for a moment
    // does not end the worker. It logs, waits one poll interval and goes on.
    let Some(db) = TestDb::new().await else {
        return;
    };
    let clock = Arc::new(SystemClock);
    let id = NewJob::new(SELF_TEST_JOB_TYPE, clock.now())
        .insert(&db.pool)
        .await;
    let (handle, stop) = stop_pair();
    let w = Arc::new(Worker::new(
        Arc::new(FlakyStore::new(&db.pool, 3, 0)),
        clock,
        config(),
        default_handlers(),
        "resilient".into(),
    ));
    let running = tokio::spawn({
        let w = w.clone();
        async move { w.run(stop).await }
    });

    assert!(
        wait_for_status(&db.pool, id, "succeeded").await,
        "the job ran after three failed claims"
    );
    handle.trigger();
    tokio::time::timeout(Duration::from_secs(3), running)
        .await
        .unwrap()
        .unwrap();
    db.cleanup().await;
}
