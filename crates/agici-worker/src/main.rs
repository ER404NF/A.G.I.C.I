//! The Rust job worker (ADR-0091). Dark by default: nothing in the repository starts it.
//!
//! It reads the same settings as `trading-platform worker` (the repository `.env`, `POSTGRES_*`, the password
//! file), works the same `jobs` table, and implements only the job types listed at startup. Stop it with Ctrl+C
//! or Ctrl+Break (Windows) or SIGINT/SIGTERM: it claims nothing new, gives a running job the shutdown grace to
//! finish, then releases it and exits with status 0.

use std::process::ExitCode;
use std::sync::Arc;

use std::time::Duration;

use agici_backfill_job::{
    BackfillDeps, JOB_TYPE as BACKFILL_JOB_TYPE, PROVIDER_ID, backfill_handler,
};
use agici_coinbase_http::{BASE_URL, CoinbaseClient};
use agici_config::Settings;
use agici_jobs::clock::SystemClock;
use agici_jobs::handlers::default_handlers;
use agici_jobs::new_worker_id;
use agici_jobs::pg::{PgJobStore, connect};
use agici_jobs::stop::stop_pair;
use agici_jobs::worker::{Worker, WorkerConfig};
use agici_runtime::budget::{SharedRateBudget, WINDOW_SECONDS, per_minute_for};
use agici_runtime::raw::RAW_SUBPATH;
use tracing::{error, info};
use tracing_subscriber::EnvFilter;

#[tokio::main]
async fn main() -> ExitCode {
    tracing_subscriber::fmt()
        .with_env_filter(
            EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("info")),
        )
        .with_target(false)
        .init();
    match run().await {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            error!("{message}");
            ExitCode::FAILURE
        }
    }
}

async fn run() -> Result<(), String> {
    let settings = Settings::load().map_err(|e| e.to_string())?;
    let pool = connect(&settings.postgres)
        .await
        .map_err(|e| format!("cannot reach the database: {e}"))?;
    let mut handlers = default_handlers();
    handlers.insert(
        BACKFILL_JOB_TYPE.to_string(),
        backfill_handler(backfill_deps(&settings, &pool)?),
    );
    let worker = Worker::new(
        Arc::new(PgJobStore::new(pool.clone())),
        Arc::new(SystemClock),
        WorkerConfig::from(&settings.worker),
        handlers,
        new_worker_id(),
    );

    let (handle, stop) = stop_pair();
    tokio::spawn(async move {
        wait_for_stop_request().await;
        info!("stop requested");
        handle.trigger();
    });

    worker.run(stop).await;
    pool.close().await;
    Ok(())
}

/// What a Coinbase backfill runs on. The base URL is the public exchange; `AGICI_COINBASE_BASE_URL` points tests at a
/// local server (it carries no credential: the candles endpoint is public).
fn backfill_deps(settings: &Settings, pool: &sqlx::PgPool) -> Result<BackfillDeps, String> {
    /// Coinbase's documented historical limit (`providers/limits.py`), of which the application uses 90%.
    const HISTORICAL_REQUESTS_PER_MINUTE: i64 = 600;
    const TIMEOUT: Duration = Duration::from_secs(15);
    let base_url =
        std::env::var("AGICI_COINBASE_BASE_URL").unwrap_or_else(|_| BASE_URL.to_string());
    let client = CoinbaseClient::new(&base_url, TIMEOUT).map_err(|e| e.to_string())?;
    let budget = per_minute_for(Some(HISTORICAL_REQUESTS_PER_MINUTE))
        .map(|per_minute| {
            SharedRateBudget::new(pool.clone(), PROVIDER_ID, per_minute, WINDOW_SECONDS)
        })
        .transpose()
        .map_err(|e| e.to_string())?;
    let data = &settings.market_data;
    Ok(BackfillDeps::new(
        pool.clone(),
        ["parquet", "market_data", "bars"]
            .iter()
            .fold(data.data_root.clone(), |path, part| path.join(part)),
        RAW_SUBPATH
            .iter()
            .fold(data.data_root.clone(), |path, part| path.join(part)),
        data.max_local_gb,
        client,
        budget,
    ))
}

#[cfg(unix)]
async fn wait_for_stop_request() {
    use tokio::signal::unix::{SignalKind, signal};
    let mut terminate = signal(SignalKind::terminate()).expect("a SIGTERM handler");
    let mut interrupt = signal(SignalKind::interrupt()).expect("a SIGINT handler");
    tokio::select! {
        _ = terminate.recv() => {}
        _ = interrupt.recv() => {}
    }
}

#[cfg(windows)]
async fn wait_for_stop_request() {
    use tokio::signal::windows::{ctrl_break, ctrl_c};
    let mut interrupt = ctrl_c().expect("a Ctrl+C handler");
    let mut break_event = ctrl_break().expect("a Ctrl+Break handler");
    tokio::select! {
        _ = interrupt.recv() => {}
        _ = break_event.recv() => {}
    }
}
