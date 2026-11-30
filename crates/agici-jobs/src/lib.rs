//! The PostgreSQL-backed job queue worker (ADR-0091): a Rust port of `trading_platform.jobs`.
//!
//! The semantics are those of M1.15 / M1.40 / M1.44 and of the Python worker: a job is claimed with
//! `FOR UPDATE SKIP LOCKED`, held under a lease that is renewed while the handler runs, and finished by a
//! statement guarded on the lease owner, so a worker that lost its lease cannot overwrite the outcome. An expired
//! lease requeues a retry-safe job with attempts left and otherwise fails it closed.
//!
//! One rule is new here, and ADR-0091 explains it: a worker claims and recovers **only the job types it
//! implements**, so it can never fail a job it does not know as "unknown".
#![forbid(unsafe_code)]

pub mod clock;
pub mod handlers;
pub mod model;
pub mod pg;
pub mod stop;
pub mod store;
pub mod worker;

/// An id that is stable for the life of the process: `host:pid:8 hex digits`, as in the Python worker.
#[must_use]
pub fn new_worker_id() -> String {
    let host = std::env::var("COMPUTERNAME")
        .or_else(|_| std::env::var("HOSTNAME"))
        .unwrap_or_else(|_| "localhost".to_string());
    let suffix = uuid::Uuid::new_v4().simple().to_string();
    format!("{host}:{}:{}", std::process::id(), &suffix[..8])
}
