//! Job handlers. Only `system.self_test` exists in Rust so far (ADR-0091); the registry is explicit, as in
//! Python (M1.15.5): a job type reaches code only through a lookup in this map, never by name from a payload.

use std::collections::HashMap;
use std::time::Duration;

use serde_json::{Value, json};

use crate::model::JobContext;
use crate::worker::{HandlerError, HandlerSpec};

pub const SELF_TEST_JOB_TYPE: &str = "system.self_test";

/// A test hook so graceful shutdown and lease renewal can be tried against a handler that is genuinely in
/// flight. The public API route never sets it.
const MAX_DELAY_SECONDS: f64 = 60.0;

/// Payload `{"message": "hello-worker"}`; result `{"echo": "hello-worker", "worker_id": "..."}`. An optional
/// numeric `delay_seconds` is clamped to `0..=60`; anything else is ignored, as in Python.
///
/// # Errors
/// If the payload has no string `message` (the error text is Python's, so stored errors read the same).
pub async fn self_test(context: JobContext) -> Result<Value, HandlerError> {
    let Some(message) = context.payload.get("message").and_then(Value::as_str) else {
        return Err(HandlerError::new(
            "ValueError",
            "system.self_test payload requires a string 'message'",
        ));
    };
    let delay = match context.payload.get("delay_seconds") {
        Some(Value::Number(number)) => number
            .as_f64()
            .map_or(0.0, |v| v.clamp(0.0, MAX_DELAY_SECONDS)),
        _ => 0.0,
    };
    if delay > 0.0 {
        tokio::time::sleep(Duration::from_secs_f64(delay)).await;
    }
    Ok(json!({ "echo": message, "worker_id": context.worker_id }))
}

/// The handlers this build can run, by job type.
#[must_use]
pub fn default_handlers() -> HashMap<String, HandlerSpec> {
    HashMap::from([(
        SELF_TEST_JOB_TYPE.to_string(),
        HandlerSpec::new(true, self_test),
    )])
}
