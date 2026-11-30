//! Provider call retry (M4.98), a port of `providers/retry.py`: exponential delay, a `Retry-After` that can
//! lengthen it, and a cap. Only the retry policy is here; classifying an error is the provider crate's job.

use std::future::Future;
use std::time::Duration;

pub const MAX_ATTEMPTS: u32 = 4;
pub const BASE_DELAY_SECONDS: f64 = 0.5;
pub const MAX_DELAY_SECONDS: f64 = 30.0;

/// What the policy needs to know about a failure.
pub trait Retryable {
    fn retryable(&self) -> bool;
    fn is_rate_limit(&self) -> bool;
    fn retry_after_seconds(&self) -> Option<f64>;
}

/// The wait after failed attempt `attempt` (counting from 1).
#[must_use]
pub fn delay_seconds(
    attempt: u32,
    base: f64,
    cap: f64,
    rate_limited: bool,
    retry_after: Option<f64>,
) -> f64 {
    let exponent = i32::try_from(attempt.saturating_sub(1)).unwrap_or(i32::MAX);
    let mut delay = (base * 2.0_f64.powi(exponent)).min(cap);
    if rate_limited
        && let Some(after) = retry_after
        && after != 0.0
    {
        delay = delay.max(after).min(cap);
    }
    delay
}

/// Run `call` until it succeeds, fails with something not retryable, or `max_attempts` is used up; `sleep` waits.
///
/// # Errors
/// The last error.
pub async fn retry<T, E, F, Fut, S, SFut>(
    max_attempts: u32,
    base: f64,
    cap: f64,
    mut sleep: S,
    mut call: F,
) -> Result<T, E>
where
    E: Retryable,
    F: FnMut() -> Fut,
    Fut: Future<Output = Result<T, E>>,
    S: FnMut(Duration) -> SFut,
    SFut: Future<Output = ()>,
{
    let mut attempt = 0_u32;
    loop {
        attempt += 1;
        match call().await {
            Ok(value) => return Ok(value),
            Err(error) => {
                if !error.retryable() || attempt >= max_attempts {
                    return Err(error);
                }
                let wait = delay_seconds(
                    attempt,
                    base,
                    cap,
                    error.is_rate_limit(),
                    error.retry_after_seconds(),
                );
                sleep(Duration::from_secs_f64(wait.max(0.0))).await;
            }
        }
    }
}
