//! The rows and codes the worker deals in.

use serde_json::Value;
use uuid::Uuid;

/// Error codes stored on a job, identical to the Python worker's.
pub const LEASE_EXPIRED_CODE: &str = "LEASE_EXPIRED";
pub const LEASE_EXPIRED_UNSAFE_CODE: &str = "LEASE_EXPIRED_UNSAFE";
pub const UNKNOWN_JOB_TYPE_CODE: &str = "UNKNOWN_JOB_TYPE";
pub const HANDLER_ERROR_CODE: &str = "HANDLER_ERROR";
pub const INTERRUPTED_CODE: &str = "INTERRUPTED";

/// Which jobs of a type this worker owns (ADR-0097, slice 2.7c): `(job_type, payload key, required value)`.
/// The provider rule is necessary but not sufficient: [`RUST_CLAIM_FILTER_SQL`] also requires the canonical
/// M4.83 payload grammar. An odd payload is left to Python, matching ADR-0094's "Rust steps aside" rule.
/// The Python queue excludes exactly the same canonical jobs (`jobs/repository.py: RUST_OWNED_JOBS`).
pub const PAYLOAD_RULES: [(&str, &str, &str); 1] =
    [("market_data.backfill", "provider_id", "coinbase_exchange")];

/// SQL claim/recovery filter shared by both PostgreSQL queries.
///
/// For handler types without a payload rule the filter is transparent. A Coinbase backfill belongs to Rust only
/// when its JSON has the typed, bounded M4.83 shape emitted by `BackfillRequest.payload()`. JSON integer strings,
/// alternate UUID spellings, missing fields and other legacy/manual forms stay with Python even when Rust's parser
/// could understand some of them. Numeric casts are inside `CASE`, so hostile non-numeric JSON cannot make the
/// claim query fail.
pub const RUST_CLAIM_FILTER_SQL: &str = r#"(
    job_type <> 'market_data.backfill'
    OR (
        job_type = 'market_data.backfill'
        AND jsonb_typeof(payload) = 'object'
        AND jsonb_typeof(payload -> 'instrument_id') = 'string'
        AND (payload ->> 'instrument_id') ~ '^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$'
        AND jsonb_typeof(payload -> 'provider_id') = 'string'
        AND (payload ->> 'provider_id') = 'coinbase_exchange'
        AND jsonb_typeof(payload -> 'feed_id') = 'string'
        AND jsonb_typeof(payload -> 'data_kind') = 'string'
        AND (payload ->> 'data_kind') = 'BAR'
        AND jsonb_typeof(payload -> 'adjustment_mode') = 'string'
        AND (payload ->> 'adjustment_mode') IN (
            'RAW', 'SPLIT_ADJUSTED', 'DIVIDEND_ADJUSTED', 'SPINOFF_ADJUSTED',
            'ALL_PROVIDER_ADJUSTED', 'DERIVED_CUSTOM'
        )
        AND jsonb_typeof(payload -> 'session_policy') = 'string'
        AND (payload ->> 'session_policy') IN (
            'REGULAR_ONLY', 'EXTENDED', 'ALL_PROVIDER', 'CONTINUOUS', 'REFERENCE_DAILY'
        )
        AND CASE
            WHEN jsonb_typeof(payload -> 'timeframe_seconds') = 'number'
             AND (payload ->> 'timeframe_seconds') ~ '^-?(0|[1-9][0-9]*)$'
            THEN (payload ->> 'timeframe_seconds')::numeric
        END BETWEEN 1 AND 9223372036854775807
        AND CASE
            WHEN jsonb_typeof(payload -> 'start_ns') = 'number'
             AND (payload ->> 'start_ns') ~ '^-?(0|[1-9][0-9]*)$'
            THEN (payload ->> 'start_ns')::numeric
        END BETWEEN -9223372036854775808 AND 9223372036854775807
        AND CASE
            WHEN jsonb_typeof(payload -> 'end_ns') = 'number'
             AND (payload ->> 'end_ns') ~ '^-?(0|[1-9][0-9]*)$'
            THEN (payload ->> 'end_ns')::numeric
        END BETWEEN -9223372036854775808 AND 9223372036854775807
        AND CASE
            WHEN jsonb_typeof(payload -> 'start_ns') = 'number'
             AND (payload ->> 'start_ns') ~ '^-?(0|[1-9][0-9]*)$'
             AND jsonb_typeof(payload -> 'end_ns') = 'number'
             AND (payload ->> 'end_ns') ~ '^-?(0|[1-9][0-9]*)$'
            THEN (payload ->> 'start_ns')::numeric < (payload ->> 'end_ns')::numeric
            ELSE FALSE
        END
    )
)"#;

/// A job as the worker needs it once it has claimed it.
#[derive(Clone, Debug, PartialEq)]
pub struct Job {
    pub id: Uuid,
    pub job_type: String,
    pub payload: Value,
    /// Already counts the attempt that is starting.
    pub attempt_count: i32,
    pub max_attempts: i32,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Progress {
    pub attempt_count: i32,
    pub max_attempts: i32,
}

/// What a handler is told about the job it runs.
#[derive(Clone, Debug)]
pub struct JobContext {
    pub job_id: String,
    pub job_type: String,
    pub payload: Value,
    pub worker_id: String,
    pub attempt: i32,
}

/// The outcome of a lease-recovery scan.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Recovered {
    pub requeued: u64,
    pub failed_closed: u64,
}
