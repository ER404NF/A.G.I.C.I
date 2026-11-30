//! One rate-limit budget shared by every process that calls a provider (M4.85), a port of
//! `marketdata/shared_ratelimit.py` over the same tables and the same advisory-lock key, so a Rust process and a
//! Python process draw from one window and one 429 backs both off.
//!
//! * every granted request is a row in `provider_rate_events` stamped with the DATABASE clock;
//! * a grant happens in one transaction holding a per-provider advisory lock;
//! * a 429 writes `provider_rate_blocks.blocked_until`, never shortening a block another process set;
//! * lower priorities are granted only while enough of the window stays free for the callers above them.

use std::time::Duration;

use chrono::{DateTime, TimeDelta, Utc};
use sha2::{Digest, Sha256};
use sqlx::PgPool;

pub const WINDOW_SECONDS: f64 = 60.0;
/// The application budget is below the documented limit (M4.85: 180 of 200).
pub const APPLICATION_SHARE: f64 = 0.9;
pub const MIN_WAIT_SECONDS: f64 = 0.05;

/// P0 to P3 (M4.85).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Priority {
    ActiveChartRepair = 0,
    UserBackfill = 1,
    WatchlistLatest = 2,
    BackgroundCompleteness = 3,
}

impl Priority {
    /// The percentage of the window that must stay free after a grant (whole percents, integer arithmetic).
    #[must_use]
    pub const fn reserve_percent(self) -> i64 {
        match self {
            Self::ActiveChartRepair => 0,
            Self::UserBackfill => 5,
            Self::WatchlistLatest => 15,
            Self::BackgroundCompleteness => 30,
        }
    }
}

#[derive(Debug, thiserror::Error)]
pub enum BudgetError {
    #[error("{0}")]
    Invalid(String),
    #[error("database error: {0}")]
    Database(#[from] sqlx::Error),
}

/// The application's budget for a provider: 90% of its documented historical limit, at least 1; `None` when no
/// limit is recorded (nothing to share).
#[must_use]
#[allow(clippy::cast_possible_truncation, clippy::cast_precision_loss)]
pub fn per_minute_for(historical_requests_per_minute: Option<i64>) -> Option<i64> {
    historical_requests_per_minute
        .map(|limit| ((limit as f64 * APPLICATION_SHARE).floor() as i64).max(1))
}

/// A stable signed 64-bit key derived from a lease name (the same in every process and language).
#[must_use]
pub fn lease_key(name: &str) -> i64 {
    let digest = Sha256::digest(name.as_bytes());
    let mut first = [0_u8; 8];
    first.copy_from_slice(&digest[..8]);
    i64::from_be_bytes(first)
}

fn seconds_between(later: DateTime<Utc>, earlier: DateTime<Utc>) -> f64 {
    let delta = later - earlier;
    delta.num_microseconds().map_or_else(
        || delta.num_milliseconds() as f64 / 1_000.0,
        |micros| micros as f64 / 1_000_000.0,
    )
}

fn window(seconds: f64) -> Result<TimeDelta, BudgetError> {
    TimeDelta::microseconds_checked_from(seconds)
        .ok_or_else(|| BudgetError::Invalid("window_seconds".into()))
}

trait MicrosFrom {
    fn microseconds_checked_from(seconds: f64) -> Option<TimeDelta>;
}

impl MicrosFrom for TimeDelta {
    #[allow(clippy::cast_possible_truncation)]
    fn microseconds_checked_from(seconds: f64) -> Option<TimeDelta> {
        let micros = (seconds * 1_000_000.0).round();
        (micros.is_finite() && micros.abs() < 9.0e18)
            .then(|| TimeDelta::microseconds(micros as i64))
    }
}

#[derive(Clone, Debug)]
pub struct SharedRateBudget {
    pool: PgPool,
    provider_id: String,
    capacity: i64,
    window: TimeDelta,
    lock_key: i64,
}

impl SharedRateBudget {
    /// # Errors
    /// For a `per_minute` below 1 or a window that is not positive.
    pub fn new(
        pool: PgPool,
        provider_id: &str,
        per_minute: i64,
        window_seconds: f64,
    ) -> Result<Self, BudgetError> {
        if per_minute < 1 {
            return Err(BudgetError::Invalid("per_minute must be at least 1".into()));
        }
        if window_seconds <= 0.0 {
            return Err(BudgetError::Invalid(
                "window_seconds must be positive".into(),
            ));
        }
        Ok(Self {
            pool,
            provider_id: provider_id.to_string(),
            capacity: per_minute,
            window: window(window_seconds)?,
            lock_key: lease_key(&format!("rate_budget:{provider_id}")),
        })
    }

    #[must_use]
    pub fn capacity(&self) -> i64 {
        self.capacity
    }

    /// Slots that must stay free after a grant to `priority`, rounded down.
    #[must_use]
    pub fn reserve(&self, priority: Priority) -> i64 {
        self.capacity * priority.reserve_percent() / 100
    }

    fn largest_cost(&self, priority: Priority) -> i64 {
        self.capacity - self.reserve(priority)
    }

    /// Wait until `cost` requests may be sent, then take them.
    ///
    /// # Errors
    /// For a cost outside `1..=largest`, or a database failure.
    pub async fn acquire(&self, cost: i64, priority: Priority) -> Result<(), BudgetError> {
        let largest = self.largest_cost(priority);
        if cost < 1 || cost > largest {
            return Err(BudgetError::Invalid(format!(
                "cost must be between 1 and {largest} for {priority:?}"
            )));
        }
        loop {
            let wait = self.try_acquire(cost, priority).await?;
            if wait <= 0.0 {
                return Ok(());
            }
            tokio::time::sleep(Duration::from_secs_f64(wait)).await;
        }
    }

    /// One attempt: `0.0` when the requests were granted (and recorded), else the seconds after which asking again
    /// can succeed.
    ///
    /// # Errors
    /// On a database failure.
    pub async fn try_acquire(&self, cost: i64, priority: Priority) -> Result<f64, BudgetError> {
        let cost32 = i32::try_from(cost).map_err(|_| BudgetError::Invalid("cost".into()))?;
        let mut tx = self.pool.begin().await?;
        sqlx::query("SELECT pg_advisory_xact_lock($1)")
            .bind(self.lock_key)
            .execute(&mut *tx)
            .await?;
        let now: DateTime<Utc> = sqlx::query_scalar("SELECT clock_timestamp()")
            .fetch_one(&mut *tx)
            .await?;
        sqlx::query("DELETE FROM provider_rate_events WHERE provider_id = $1 AND at <= $2")
            .bind(&self.provider_id)
            .bind(now - self.window)
            .execute(&mut *tx)
            .await?;
        let blocked_until: Option<DateTime<Utc>> = sqlx::query_scalar(
            "SELECT blocked_until FROM provider_rate_blocks WHERE provider_id = $1",
        )
        .bind(&self.provider_id)
        .fetch_optional(&mut *tx)
        .await?;
        if let Some(until) = blocked_until
            && until > now
        {
            tx.commit().await?;
            return Ok(MIN_WAIT_SECONDS.max(seconds_between(until, now)));
        }
        let (used, oldest): (i64, Option<DateTime<Utc>>) = sqlx::query_as(
            "SELECT COALESCE(SUM(cost), 0)::bigint, MIN(at) FROM provider_rate_events WHERE provider_id = $1",
        )
        .bind(&self.provider_id)
        .fetch_one(&mut *tx)
        .await?;
        if self.capacity - used - cost >= self.reserve(priority) {
            sqlx::query(
                "INSERT INTO provider_rate_events (provider_id, at, cost) VALUES ($1, $2, $3)",
            )
            .bind(&self.provider_id)
            .bind(now)
            .bind(cost32)
            .execute(&mut *tx)
            .await?;
            tx.commit().await?;
            return Ok(0.0);
        }
        tx.commit().await?;
        let Some(oldest) = oldest else {
            return Ok(MIN_WAIT_SECONDS); // cannot happen (nothing used, yet no room): never spin
        };
        Ok(MIN_WAIT_SECONDS.max(seconds_between(oldest + self.window, now)))
    }

    /// A 429: nobody (in any process) sends anything to this provider for `seconds`.
    ///
    /// # Errors
    /// On a database failure.
    pub async fn note_rate_limited(&self, seconds: f64) -> Result<(), BudgetError> {
        if seconds <= 0.0 || !seconds.is_finite() {
            return Ok(());
        }
        let mut tx = self.pool.begin().await?;
        sqlx::query("SELECT pg_advisory_xact_lock($1)")
            .bind(self.lock_key)
            .execute(&mut *tx)
            .await?;
        let now: DateTime<Utc> = sqlx::query_scalar("SELECT clock_timestamp()")
            .fetch_one(&mut *tx)
            .await?;
        let until = now + window(seconds)?;
        sqlx::query(
            "INSERT INTO provider_rate_blocks (provider_id, blocked_until, updated_at) VALUES ($1, $2, $3) \
             ON CONFLICT (provider_id) DO UPDATE SET \
                 blocked_until = GREATEST(provider_rate_blocks.blocked_until, $2), updated_at = $3",
        )
        .bind(&self.provider_id)
        .bind(until)
        .bind(now)
        .execute(&mut *tx)
        .await?;
        tx.commit().await?;
        Ok(())
    }

    /// The unused part of the window.
    ///
    /// # Errors
    /// On a database failure.
    pub async fn remaining(&self) -> Result<i64, BudgetError> {
        let now: DateTime<Utc> = sqlx::query_scalar("SELECT clock_timestamp()")
            .fetch_one(&self.pool)
            .await?;
        let used: i64 = sqlx::query_scalar(
            "SELECT COALESCE(SUM(cost), 0)::bigint FROM provider_rate_events WHERE provider_id = $1 AND at > $2",
        )
        .bind(&self.provider_id)
        .bind(now - self.window)
        .fetch_one(&self.pool)
        .await?;
        Ok(self.capacity - used)
    }
}

#[cfg(test)]
mod tests {
    use super::{Priority, lease_key, per_minute_for};

    #[test]
    fn the_application_share_is_ninety_percent_rounded_down() {
        assert_eq!(per_minute_for(Some(200)), Some(180));
        assert_eq!(per_minute_for(Some(600)), Some(540));
        assert_eq!(per_minute_for(Some(1)), Some(1));
        assert_eq!(per_minute_for(None), None);
    }

    #[test]
    fn reserves_grow_with_the_priority_number() {
        let percents: Vec<i64> = [
            Priority::ActiveChartRepair,
            Priority::UserBackfill,
            Priority::WatchlistLatest,
            Priority::BackgroundCompleteness,
        ]
        .iter()
        .map(|p| p.reserve_percent())
        .collect();
        assert_eq!(percents, [0, 5, 15, 30]);
    }

    #[test]
    fn the_lock_key_is_stable() {
        assert_eq!(lease_key("rate_budget:x"), lease_key("rate_budget:x"));
        assert_ne!(lease_key("rate_budget:x"), lease_key("rate_budget:y"));
    }
}
