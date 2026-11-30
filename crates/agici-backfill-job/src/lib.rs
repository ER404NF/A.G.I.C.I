//! The `market_data.backfill` job for Coinbase (ADR-0097, slice 2.7b): a port of `marketdata/backfill.py`,
//! `backfill_job.py` and the ingest step of `ingest.py`, built from the pieces of slices 2.4 to 2.7a.
//!
//! Only the `coinbase_exchange` provider exists in Rust. For any other provider the job fails with the same plain
//! reason Python gives when no adapter is registered; it is the claim rule (slice 2.7c) that keeps such jobs away from
//! a Rust worker. Nothing here is wired into the worker binary yet.
#![forbid(unsafe_code)]

use std::path::PathBuf;
use std::time::Duration;

use agici_backfill::{Limits, Request, clamp_to_provider, merge_intervals, missing_intervals};
use agici_coinbase::{MAX_CANDLES, plan_chunks};
use agici_coinbase_http::{BASE_URL, Category, CoinbaseClient, FetchError, Fetched, RawAnswer};
use agici_jobs::worker::{HandlerError, HandlerSpec};
use agici_marketdb::{
    DbError, RawArtifact, RunOutcome, Series, coverage_intervals, extend_coverage,
    finish_ingest_run, market_data_build_id, open_gaps, register_files, register_raw_artifact,
    set_gap_status, start_ingest_run,
};
use agici_runtime::budget::{BudgetError, Priority, SharedRateBudget};
use agici_runtime::disk::backfill_pause_reason;
use agici_runtime::raw::RawArtifactStore;
use agici_runtime::retry::{BASE_DELAY_SECONDS, MAX_ATTEMPTS, MAX_DELAY_SECONDS, Retryable, retry};
use agici_store::{Bar, latest_revisions, write_bars};
use chrono::{DateTime, Utc};
use serde_json::{Value, json};
use sqlx::PgPool;
use uuid::Uuid;

pub const JOB_TYPE: &str = "market_data.backfill";
pub const PROVIDER_ID: &str = "coinbase_exchange";
pub const FEED_ID: &str = "public_rest";
const DATA_KIND: &str = "bars";
const NS_PER_SECOND: i64 = 1_000_000_000;
const NORMALIZATION_VERSION: &str = "1";
const AGGREGATION_VERSION: &str = "1";
const REVISION_POLICY: &str = "highest-revision";
const QUALITY: &str = "EXCHANGE_PUBLIC_LIVE";
/// A cautious default when a provider says "slow down" without saying for how long, not a provider fact.
const DEFAULT_RATE_LIMIT_PENALTY_SECONDS: f64 = 5.0;
const DEFAULT_SETTLE_AFTER_SECONDS: i64 = 90;

/// A job that cannot finish: a kind (Python's exception class name) and a message safe to show.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct JobError {
    pub kind: String,
    pub message: String,
}

impl JobError {
    fn new(kind: &str, message: impl Into<String>) -> Self {
        Self {
            kind: kind.to_string(),
            message: message.into(),
        }
    }

    fn provider(category: &str, message: &str) -> Self {
        Self::provider_named(PROVIDER_ID, category, message)
    }

    fn provider_named(provider_id: &str, category: &str, message: &str) -> Self {
        Self::new(
            "ProviderError",
            format!("{provider_id}: {category}: {message}"),
        )
    }
}

impl From<DbError> for JobError {
    fn from(error: DbError) -> Self {
        Self::new("DatabaseError", error.to_string())
    }
}

impl From<BudgetError> for JobError {
    fn from(error: BudgetError) -> Self {
        Self::new("DatabaseError", error.to_string())
    }
}

impl From<sqlx::Error> for JobError {
    fn from(error: sqlx::Error) -> Self {
        Self::new("DatabaseError", error.to_string())
    }
}

/// Everything the job runs on.
#[derive(Clone, Debug)]
pub struct BackfillDeps {
    pub pool: PgPool,
    pub bars_root: PathBuf,
    pub raw_root: PathBuf,
    pub max_local_gb: i64,
    pub client: CoinbaseClient,
    /// `None` when no request limit is recorded for the provider.
    pub budget: Option<SharedRateBudget>,
    /// The clock the adapter stamps bars with; `None` reads the system clock (tests fix it).
    pub fixed_clock_ns: Option<i64>,
    pub settle_after_seconds: i64,
    pub retry_base_seconds: f64,
}

impl BackfillDeps {
    #[must_use]
    pub fn new(
        pool: PgPool,
        bars_root: PathBuf,
        raw_root: PathBuf,
        max_local_gb: i64,
        client: CoinbaseClient,
        budget: Option<SharedRateBudget>,
    ) -> Self {
        Self {
            pool,
            bars_root,
            raw_root,
            max_local_gb,
            client,
            budget,
            fixed_clock_ns: None,
            settle_after_seconds: DEFAULT_SETTLE_AFTER_SECONDS,
            retry_base_seconds: BASE_DELAY_SECONDS,
        }
    }

    fn clock_ns(&self) -> i64 {
        self.fixed_clock_ns
            .unwrap_or_else(agici_coinbase_http::now_ns)
    }
}

/// A provider call that failed, with what the retry policy needs to know.
#[derive(Debug)]
enum CallError {
    Fetch(FetchError),
    Budget(BudgetError),
}

impl Retryable for CallError {
    fn retryable(&self) -> bool {
        matches!(self, Self::Fetch(e) if e.category.retryable())
    }
    fn is_rate_limit(&self) -> bool {
        matches!(self, Self::Fetch(e) if e.category == Category::RateLimit)
    }
    fn retry_after_seconds(&self) -> Option<f64> {
        match self {
            Self::Fetch(e) => e.retry_after_seconds,
            Self::Budget(_) => None,
        }
    }
}

fn fetch_failure(error: &FetchError) -> JobError {
    JobError::provider(error.category.as_str(), &error.message)
}

/// The answer of one job, as `BackfillResult.as_result` reports it.
#[derive(Debug, Default)]
struct Outcome {
    requested: (i64, i64),
    missing: Vec<(i64, i64)>,
    chunks_fetched: u64,
    bars_written: u64,
    new_files: u64,
    gaps_resolved: u64,
    gaps_unresolvable: u64,
    notes: Vec<String>,
    paused_reason: Option<String>,
}

impl Outcome {
    fn as_result(&self) -> Value {
        json!({
            "requested": [self.requested.0.to_string(), self.requested.1.to_string()],
            "missing": self.missing.iter().map(|(s, e)| json!([s.to_string(), e.to_string()])).collect::<Vec<_>>(),
            "chunks_fetched": self.chunks_fetched,
            "bars_written": self.bars_written,
            "new_files": self.new_files,
            "gaps_resolved": self.gaps_resolved,
            "gaps_unresolvable": self.gaps_unresolvable,
            "notes": self.notes,
            "paused_reason": self.paused_reason,
        })
    }
}

fn series_of<'a>(request: &'a Request, instrument: Uuid) -> Series<'a> {
    Series {
        instrument_id: instrument,
        provider_id: &request.provider_id,
        feed_id: &request.feed_id,
        data_kind: DATA_KIND,
        timeframe_seconds: i32::try_from(request.timeframe_seconds).ok(),
        adjustment_mode: Some(&request.adjustment_mode),
    }
}

/// `(missing, repairable gap windows)`: the planner's view of one series.
async fn plan_missing(
    pool: &PgPool,
    request: &Request,
    instrument: Uuid,
) -> Result<Vec<(i64, i64)>, JobError> {
    let mut conn = pool.acquire().await?;
    let covered = coverage_intervals(&mut conn, &series_of(request, instrument)).await?;
    let gaps: Vec<(i64, i64)> = open_gaps(
        &mut conn,
        instrument,
        &request.provider_id,
        &request.feed_id,
        DATA_KIND,
    )
    .await?
    .into_iter()
    .filter(|g| i64::from(g.timeframe_seconds) == request.timeframe_seconds && g.status == "OPEN")
    .map(|g| (g.start_ns, g.end_ns))
    .collect();
    Ok(missing_intervals(
        (request.start_ns, request.end_ns),
        &covered,
        &gaps,
    ))
}

fn store_bar(request: &Request, bar: &agici_coinbase::Bar, now_ns: i64) -> Bar {
    Bar {
        instrument_id: request.instrument_id.clone(),
        provider_id: PROVIDER_ID.to_string(),
        feed_id: FEED_ID.to_string(),
        quality: QUALITY.to_string(),
        timeframe_seconds: i32::try_from(request.timeframe_seconds).unwrap_or(i32::MAX),
        bar_start_ns: bar.start_ns,
        bar_end_ns: bar.end_ns,
        open: bar.open.clone(),
        high: bar.high.clone(),
        low: bar.low.clone(),
        close: bar.close.clone(),
        volume: bar.volume.clone(),
        vwap: None,
        trade_count: None,
        adjustment_mode: "RAW".to_string(),
        aggregation_origin: "PROVIDER_NATIVE".to_string(),
        session_kind: "CONTINUOUS_24_7".to_string(),
        revision: 1,
        settlement_state: if bar.provisional {
            "PROVISIONAL"
        } else {
            "SETTLED_BY_POLICY"
        }
        .to_string(),
        received_at_ns: now_ns,
        last_observed_at_ns: now_ns,
    }
}

/// A provider answer that does not belong to the requested series or window is a schema failure, never quietly
/// stored.
fn validated(window: (i64, i64), bars: &[agici_coinbase::Bar]) -> Result<(), JobError> {
    if bars
        .iter()
        .any(|b| !(window.0..window.1).contains(&b.start_ns))
    {
        return Err(JobError::provider(
            "SCHEMA",
            "provider returned a bar outside the requested series or window",
        ));
    }
    Ok(())
}

fn raw_request(raw: &RawAnswer, granularity: i64) -> Value {
    json!({
        "method": "GET",
        "host": BASE_URL,
        "path": raw.path,
        "granularity": granularity.to_string(),
        "start": raw.query_start,
        "end": raw.query_end,
    })
}

/// Keep each raw answer and its manifest row. A failure is reported, not raised: the raw copy is forensic and the
/// bars are the product.
async fn store_raw(
    deps: &BackfillDeps,
    request: &Request,
    instrument: Uuid,
    window: (i64, i64),
    answers: &[RawAnswer],
    now: DateTime<Utc>,
) -> Result<(), String> {
    let store = RawArtifactStore::new(deps.raw_root.clone());
    for answer in answers {
        let body = answer.body.clone();
        let (provider, feed) = (request.provider_id.clone(), request.feed_id.clone());
        let writer = store.clone();
        let written = tokio::task::spawn_blocking(move || {
            writer.write_rest_bars(&provider, &feed, now, &body)
        })
        .await
        .map_err(|_| "JoinError".to_string())?
        .map_err(|_| "RawArtifactError".to_string())?;
        let json_request = raw_request(answer, request.timeframe_seconds);
        let artifact = RawArtifact {
            kind: "REST_BARS",
            provider_id: &request.provider_id,
            feed_id: &request.feed_id,
            instrument_id: Some(instrument),
            timeframe_seconds: i32::try_from(request.timeframe_seconds).ok(),
            window_start_ns: Some(window.0),
            window_end_ns: Some(window.1),
            relative_path: &written.relative_path,
            content_sha256: &written.content_sha256,
            raw_bytes: i64::try_from(written.raw_bytes).unwrap_or(i64::MAX),
            stored_bytes: i64::try_from(written.stored_bytes).unwrap_or(i64::MAX),
            request: &json_request,
            http_status: Some(i32::from(answer.status)),
            created_at: now,
        };
        let mut tx = deps
            .pool
            .begin()
            .await
            .map_err(|_| "DatabaseError".to_string())?;
        register_raw_artifact(&mut tx, &artifact)
            .await
            .map_err(|_| "DatabaseError".to_string())?;
        tx.commit().await.map_err(|_| "DatabaseError".to_string())?;
    }
    Ok(())
}

struct Ingested {
    bars_written: u64,
    new_files: u64,
    gaps_resolved: u64,
}

/// One ingest run: an ingest-run row, the Parquet files, then ONE transaction for the manifest, the coverage and the
/// gap closing (M4.90), and the run's outcome.
async fn ingest_bars(
    deps: &BackfillDeps,
    request: &Request,
    instrument: Uuid,
    bars: Vec<Bar>,
    window: (i64, i64),
    request_count: i32,
    now: DateTime<Utc>,
) -> Result<Ingested, JobError> {
    let latest = latest_revisions(bars);
    if latest.is_empty() {
        return Err(JobError::new("ValueError", "nothing to ingest"));
    }
    let mut conn = deps.pool.acquire().await?;
    let run_id = start_ingest_run(
        &mut conn,
        PROVIDER_ID,
        Some(FEED_ID),
        DATA_KIND,
        None,
        Some(window.0),
        Some(window.1),
        NORMALIZATION_VERSION,
        now,
    )
    .await?;
    drop(conn);

    let attempt = register_and_cover(deps, request, instrument, &latest, window, now).await;
    let mut conn = deps.pool.acquire().await?;
    match attempt {
        Ok(ingested) => {
            finish_ingest_run(
                &mut conn,
                run_id,
                Utc::now(),
                &RunOutcome {
                    ok: true,
                    request_count,
                    row_count: i64::try_from(latest.len()).unwrap_or(i64::MAX),
                    ..RunOutcome::default()
                },
            )
            .await?;
            Ok(ingested)
        }
        Err(error) => {
            let summary = format!("{}: {}", error.kind, error.message);
            finish_ingest_run(
                &mut conn,
                run_id,
                Utc::now(),
                &RunOutcome {
                    ok: false,
                    request_count,
                    error_summary: Some(&summary),
                    ..RunOutcome::default()
                },
            )
            .await?;
            Err(error)
        }
    }
}

async fn register_and_cover(
    deps: &BackfillDeps,
    request: &Request,
    instrument: Uuid,
    latest: &[Bar],
    window: (i64, i64),
    now: DateTime<Utc>,
) -> Result<Ingested, JobError> {
    let bars_root = deps.bars_root.clone();
    let to_write = latest.to_vec();
    // 1. publish the files (idempotent)
    let files = tokio::task::spawn_blocking(move || write_bars(&bars_root, to_write))
        .await
        .map_err(|e| JobError::new("JoinError", e.to_string()))?
        .map_err(|e| JobError::new("StoreError", e.0))?;
    let timeframe = i32::try_from(request.timeframe_seconds).unwrap_or(i32::MAX);
    let series_files: Vec<_> = files
        .iter()
        .filter(|f| {
            f.provider_id == PROVIDER_ID && f.feed_id == FEED_ID && f.timeframe_seconds == timeframe
        })
        .cloned()
        .collect();
    let hashes: Vec<String> = series_files
        .iter()
        .map(|f| f.content_sha256.clone())
        .collect();
    let build_id = market_data_build_id(
        PROVIDER_ID,
        FEED_ID,
        &hashes,
        NORMALIZATION_VERSION,
        "RAW",
        AGGREGATION_VERSION,
        REVISION_POLICY,
    );

    // 2. one transaction for all metadata
    let mut tx = deps.pool.begin().await?;
    let new_files = register_files(&mut tx, &series_files, &build_id).await?;
    let span = request.timeframe_seconds * NS_PER_SECOND;
    let mut starts: Vec<i64> = latest.iter().map(|b| b.bar_start_ns).collect();
    starts.sort_unstable();
    let first = starts[0];
    let last = starts[starts.len() - 1];
    let start_ns = window.0.min(first);
    let end_ns = window.1.max(last + span);
    extend_coverage(
        &mut tx,
        &series_of(request, instrument),
        start_ns,
        end_ns,
        QUALITY,
        now,
    )
    .await?;
    let present: std::collections::BTreeSet<i64> = starts.iter().copied().collect();
    let mut resolved = 0_u64;
    for gap in open_gaps(
        &mut tx,
        instrument,
        &request.provider_id,
        &request.feed_id,
        DATA_KIND,
    )
    .await?
    {
        if i64::from(gap.timeframe_seconds) != request.timeframe_seconds {
            continue;
        }
        let mut cursor = gap.start_ns;
        let mut filled = cursor < gap.end_ns;
        while cursor < gap.end_ns {
            if !present.contains(&cursor) {
                filled = false;
                break;
            }
            cursor += span;
        }
        if filled {
            set_gap_status(&mut tx, gap.gap_id, "RESOLVED", now, None).await?;
            resolved += 1;
        }
    }
    tx.commit().await?;
    Ok(Ingested {
        bars_written: latest.len() as u64,
        new_files,
        gaps_resolved: resolved,
    })
}

/// The provider answered and has NO bars for the window (holiday, halted, not listed): that is coverage (we asked),
/// and no bar is invented.
async fn record_empty_answer(
    deps: &BackfillDeps,
    request: &Request,
    instrument: Uuid,
    window: (i64, i64),
    now: DateTime<Utc>,
) -> Result<(), JobError> {
    let mut tx = deps.pool.begin().await?;
    extend_coverage(
        &mut tx,
        &series_of(request, instrument),
        window.0,
        window.1,
        QUALITY,
        now,
    )
    .await?;
    tx.commit().await?;
    Ok(())
}

/// An open gap wholly inside what the provider answered, and still not filled, is something the provider does not
/// have: UNRESOLVABLE (never faked).
async fn close_answered_gaps(
    deps: &BackfillDeps,
    request: &Request,
    instrument: Uuid,
    answered: &[(i64, i64)],
    now: DateTime<Utc>,
) -> Result<u64, JobError> {
    if answered.is_empty() {
        return Ok(0);
    }
    let merged = merge_intervals(answered);
    let mut closed = 0;
    let mut tx = deps.pool.begin().await?;
    for gap in open_gaps(
        &mut tx,
        instrument,
        &request.provider_id,
        &request.feed_id,
        DATA_KIND,
    )
    .await?
    {
        if i64::from(gap.timeframe_seconds) != request.timeframe_seconds || gap.status != "OPEN" {
            continue;
        }
        if merged
            .iter()
            .any(|(s, e)| *s <= gap.start_ns && gap.end_ns <= *e)
        {
            set_gap_status(&mut tx, gap.gap_id, "UNRESOLVABLE", now, None).await?;
            closed += 1;
        }
    }
    tx.commit().await?;
    Ok(closed)
}

async fn fetch_window(
    deps: &BackfillDeps,
    request: &Request,
    symbol: &str,
    window: (i64, i64),
) -> Result<Fetched, JobError> {
    let clock = deps.clock_ns();
    let result = retry(
        MAX_ATTEMPTS,
        deps.retry_base_seconds,
        MAX_DELAY_SECONDS,
        |wait: Duration| tokio::time::sleep(wait),
        || async {
            // every ATTEMPT draws from the budget, retries included (M4.85: no retry storm)
            if let Some(budget) = &deps.budget {
                budget
                    .acquire(1, Priority::UserBackfill)
                    .await
                    .map_err(CallError::Budget)?;
            }
            match deps
                .client
                .fetch_bars(
                    symbol,
                    request.timeframe_seconds,
                    window.0,
                    window.1,
                    clock,
                    deps.settle_after_seconds,
                )
                .await
            {
                Ok(fetched) => Ok(fetched),
                Err(error) => {
                    if let (Some(budget), Category::RateLimit) = (&deps.budget, error.category) {
                        // the provider said "slow down": EVERY caller of it waits, in every process
                        budget
                            .note_rate_limited(
                                error
                                    .retry_after_seconds
                                    .filter(|s| *s != 0.0)
                                    .unwrap_or(DEFAULT_RATE_LIMIT_PENALTY_SECONDS),
                            )
                            .await
                            .map_err(CallError::Budget)?;
                    }
                    Err(CallError::Fetch(error))
                }
            }
        },
    )
    .await;
    result.map_err(|e| match e {
        CallError::Fetch(error) => fetch_failure(&error),
        CallError::Budget(error) => JobError::from(error),
    })
}

/// Fetch and store what is missing for `request`. Safe to run again after any failure.
async fn run_backfill(
    deps: &BackfillDeps,
    request: &Request,
    instrument: Uuid,
    symbol: &str,
    now: DateTime<Utc>,
) -> Result<Outcome, JobError> {
    let now_ns = now.timestamp() * NS_PER_SECOND;
    let limits = Limits::default(); // Coinbase records no recent window, intraday depth or history start
    let mut result = Outcome {
        requested: (request.start_ns, request.end_ns),
        ..Outcome::default()
    };
    let missing = plan_missing(&deps.pool, request, instrument).await?;
    let mut answered: Vec<(i64, i64)> = Vec::new();
    for interval in missing {
        if result.paused_reason.is_some() {
            break;
        }
        let clamped = clamp_to_provider(interval, request.timeframe_seconds, Some(&limits), now_ns)
            .ok_or_else(|| JobError::new("ValueError", "the range cannot be clamped"))?;
        for note in &clamped.notes {
            if !result.notes.contains(note) {
                result.notes.push(note.clone());
            }
        }
        let Some(clamped_interval) = clamped.interval else {
            continue;
        };
        result.missing.push(clamped_interval);
        let chunks = plan_chunks(
            clamped_interval.0,
            clamped_interval.1,
            request.timeframe_seconds,
            MAX_CANDLES,
        )
        .ok_or_else(|| JobError::new("ValueError", "the range cannot be planned"))?;
        for chunk in chunks {
            let root = deps.bars_root.clone();
            let gb = deps.max_local_gb;
            let reason = tokio::task::spawn_blocking(move || backfill_pause_reason(&root, gb))
                .await
                .map_err(|e| JobError::new("JoinError", e.to_string()))?
                .map_err(|m| JobError::new("ValueError", m))?;
            if let Some(reason) = reason {
                result.paused_reason = Some(reason.clone());
                result.notes.push(reason);
                break;
            }
            let window = (
                chunk.start_ns.max(clamped_interval.0),
                chunk.end_ns.min(clamped_interval.1),
            );
            let fetched = fetch_window(deps, request, symbol, window).await?;
            validated(window, &fetched.bars)?;
            result.chunks_fetched += 1;
            if !fetched.raw.is_empty()
                && let Err(kind) =
                    store_raw(deps, request, instrument, window, &fetched.raw, now).await
            {
                let note = format!("raw provider answer not stored: {kind}");
                if !result.notes.contains(&note) {
                    result.notes.push(note);
                }
            }
            if fetched.bars.is_empty() {
                record_empty_answer(deps, request, instrument, window, now).await?;
            } else {
                let clock = deps.clock_ns();
                let bars: Vec<Bar> = fetched
                    .bars
                    .iter()
                    .map(|b| store_bar(request, b, clock))
                    .collect();
                let ingested = ingest_bars(
                    deps,
                    request,
                    instrument,
                    bars,
                    window,
                    i32::try_from(fetched.request_count).unwrap_or(i32::MAX),
                    now,
                )
                .await?;
                result.bars_written += ingested.bars_written;
                result.new_files += ingested.new_files;
                result.gaps_resolved += ingested.gaps_resolved;
            }
            answered.push(window);
        }
    }
    result.gaps_unresolvable +=
        close_answered_gaps(deps, request, instrument, &answered, now).await?;
    Ok(result)
}

/// Run one `market_data.backfill` payload at time `now`.
///
/// # Errors
/// A [`JobError`] whose kind and message are Python's for the same failure.
pub async fn execute_backfill_job(
    payload: &Value,
    deps: &BackfillDeps,
    now: DateTime<Utc>,
) -> Result<Value, JobError> {
    let request = Request::from_payload(payload).ok_or_else(|| {
        JobError::new(
            "ValueError",
            "the payload is outside what the Rust backfill reads",
        )
    })?;
    if request.provider_id != PROVIDER_ID {
        return Err(JobError::provider_named(
            &request.provider_id,
            "INVALID_REQUEST",
            "no adapter is configured for this provider in this build",
        ));
    }
    let instrument: Uuid = request
        .instrument_id
        .parse()
        .map_err(|_| JobError::new("ValueError", "instrument_id"))?;
    let symbol: Option<String> =
        sqlx::query_scalar("SELECT display_symbol FROM instruments WHERE instrument_id = $1")
            .bind(instrument)
            .fetch_optional(&deps.pool)
            .await?;
    let Some(symbol) = symbol else {
        return Err(JobError::new(
            "BackfillJobError",
            "the instrument does not exist",
        ));
    };
    if request.adjustment_mode != "RAW" {
        return Err(JobError::provider(
            "INVALID_REQUEST",
            "crypto bars have no adjustment modes",
        ));
    }
    Ok(run_backfill(deps, &request, instrument, &symbol, now)
        .await?
        .as_result())
}

/// The job as a worker handler. Retry-safe, like the Python handler: fetching is read-only and storage is
/// content-addressed and idempotent, so a crashed run is simply run again and only what is still missing is fetched.
#[must_use]
pub fn backfill_handler(deps: BackfillDeps) -> HandlerSpec {
    HandlerSpec::new(true, move |context| {
        let deps = deps.clone();
        async move {
            execute_backfill_job(&context.payload, &deps, Utc::now())
                .await
                .map_err(|e| HandlerError::new(e.kind, e.message))
        }
    })
}
