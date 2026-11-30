//! The queue's storage semantics against a real PostgreSQL (M1.15.2, M1.15.3, M1.44): the Rust counterpart of
//! `apps/api/tests/integration/test_jobs_postgres.py`, case for case.

mod common;

use std::collections::HashSet;
use std::time::Duration;

use agici_jobs::model::{LEASE_EXPIRED_CODE, LEASE_EXPIRED_UNSAFE_CODE, Recovered};
use agici_jobs::pg::PgJobStore;
use agici_jobs::store::JobStore;
use chrono::{DateTime, TimeZone, Utc};
use common::{NewJob, TestDb, row};
use serde_json::Value;

const LEASE: Duration = Duration::from_secs(60);

fn t0() -> DateTime<Utc> {
    Utc.with_ymd_and_hms(2026, 3, 1, 12, 0, 0).unwrap()
}

fn types(names: &[&str]) -> Vec<String> {
    names.iter().map(|n| (*n).to_string()).collect()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn one_job_two_workers_exactly_one_claims_it() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let store = PgJobStore::new(db.pool.clone());
    let id = NewJob::new("t.job", t0()).insert(&db.pool).await;
    let handled = types(&["t.job"]);

    let (a, b) = tokio::join!(
        store.claim_next("worker-a", t0(), LEASE, &handled),
        store.claim_next("worker-b", t0(), LEASE, &handled),
    );
    let claimed: Vec<_> = [a.unwrap(), b.unwrap()].into_iter().flatten().collect();
    assert_eq!(claimed.len(), 1, "exactly one worker holds the job");
    assert_eq!(claimed[0].id, id);
    assert_eq!(claimed[0].attempt_count, 1);
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn truly_concurrent_claims_never_double_lease() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let store = std::sync::Arc::new(PgJobStore::new(db.pool.clone()));
    let handled = types(&["t.job"]);
    let mut ids = HashSet::new();
    for _ in 0..8 {
        ids.insert(NewJob::new("t.job", t0()).insert(&db.pool).await);
    }

    let mut tasks = Vec::new();
    for n in 0..24 {
        let store = store.clone();
        let handled = handled.clone();
        tasks.push(tokio::spawn(async move {
            store
                .claim_next(&format!("worker-{n}"), t0(), LEASE, &handled)
                .await
                .unwrap()
        }));
    }
    let mut claimed = Vec::new();
    for task in tasks {
        if let Some(job) = task.await.unwrap() {
            claimed.push(job.id);
        }
    }
    let distinct: HashSet<_> = claimed.iter().copied().collect();
    assert_eq!(claimed.len(), 8, "every job claimed once");
    assert_eq!(distinct, ids, "no job claimed twice");
    for id in ids {
        assert_eq!(row(&db.pool, id).await.attempt_count, 1);
    }
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn priority_order_then_fifo_and_future_jobs_are_not_claimable() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let store = PgJobStore::new(db.pool.clone());
    let handled = types(&["t.job"]);
    let first_100 = NewJob::new("t.job", t0()).insert(&db.pool).await;
    let urgent = NewJob::new("t.job", t0())
        .priority(50)
        .insert(&db.pool)
        .await;
    let second_100 = NewJob::new("t.job", t0()).insert(&db.pool).await;
    let later = t0() + chrono::TimeDelta::seconds(10);
    let future = NewJob::new("t.job", later)
        .priority(1)
        .insert(&db.pool)
        .await;

    let mut order = Vec::new();
    while let Some(job) = store.claim_next("w", t0(), LEASE, &handled).await.unwrap() {
        order.push(job.id);
    }
    assert_eq!(order, [urgent, first_100, second_100]);
    assert_eq!(
        row(&db.pool, future).await.status,
        "queued",
        "not available yet"
    );

    let job = store
        .claim_next("w", later, LEASE, &handled)
        .await
        .unwrap()
        .expect("available now");
    assert_eq!(job.id, future);
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_leased_job_is_hidden_until_the_lease_expires_then_requeued_once() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let store = PgJobStore::new(db.pool.clone());
    let handled = types(&["t.job"]);
    let id = NewJob::new("t.job", t0()).insert(&db.pool).await;

    assert!(
        store
            .claim_next("a", t0(), LEASE, &handled)
            .await
            .unwrap()
            .is_some()
    );
    assert!(
        store
            .claim_next("b", t0(), LEASE, &handled)
            .await
            .unwrap()
            .is_none(),
        "a leased job is hidden from other workers"
    );

    let after = t0() + chrono::TimeDelta::seconds(61);
    let first = store
        .recover_expired_leases(after, &handled, &handled)
        .await
        .unwrap();
    assert_eq!(
        first,
        Recovered {
            requeued: 1,
            failed_closed: 0
        }
    );
    let second = store
        .recover_expired_leases(after, &handled, &handled)
        .await
        .unwrap();
    assert_eq!(
        second,
        Recovered::default(),
        "once per expiry: the lease was cleared"
    );

    let claimed = store
        .claim_next("b", after, LEASE, &handled)
        .await
        .unwrap()
        .expect("claimable again");
    assert_eq!((claimed.id, claimed.attempt_count), (id, 2));
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_worker_that_lost_its_lease_cannot_overwrite_the_outcome() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let store = PgJobStore::new(db.pool.clone());
    let handled = types(&["t.job"]);
    let id = NewJob::new("t.job", t0()).insert(&db.pool).await;

    store
        .claim_next("slow", t0(), LEASE, &handled)
        .await
        .unwrap()
        .expect("claimed");
    let after = t0() + chrono::TimeDelta::seconds(61);
    store
        .recover_expired_leases(after, &handled, &handled)
        .await
        .unwrap();
    store
        .claim_next("fast", after, LEASE, &handled)
        .await
        .unwrap()
        .expect("reclaimed");

    let result = serde_json::json!({"from": "slow"});
    assert!(
        !store.complete(id, "slow", &result, after).await.unwrap(),
        "stale complete"
    );
    assert!(
        !store.renew_lease(id, "slow", after).await.unwrap(),
        "stale renew"
    );
    assert!(
        !store
            .fail_or_retry(id, "slow", "X", "x", after, None)
            .await
            .unwrap(),
        "stale fail"
    );
    assert_eq!(
        row(&db.pool, id).await.status,
        "running",
        "the new owner's job is untouched"
    );

    let done = serde_json::json!({"from": "fast"});
    assert!(store.complete(id, "fast", &done, after).await.unwrap());
    let finished = row(&db.pool, id).await;
    assert_eq!(
        (finished.status.as_str(), finished.result),
        ("succeeded", Some(done))
    );
    assert!(finished.lease_owner.is_none() && finished.lease_expires_at.is_none());
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn an_expired_lease_fails_closed_unless_retry_safe_with_attempts_left() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let store = PgJobStore::new(db.pool.clone());
    let handled = types(&["t.safe", "t.unsafe"]);
    let retry_safe = types(&["t.safe"]);
    let requeue = NewJob::new("t.safe", t0()).insert(&db.pool).await;
    let exhausted = NewJob::new("t.safe", t0())
        .max_attempts(1)
        .insert(&db.pool)
        .await;
    let risky = NewJob::new("t.unsafe", t0()).insert(&db.pool).await;
    while store
        .claim_next("w", t0(), LEASE, &handled)
        .await
        .unwrap()
        .is_some()
    {}

    let after = t0() + chrono::TimeDelta::seconds(61);
    let recovered = store
        .recover_expired_leases(after, &handled, &retry_safe)
        .await
        .unwrap();
    assert_eq!(
        recovered,
        Recovered {
            requeued: 1,
            failed_closed: 2
        }
    );

    let requeued = row(&db.pool, requeue).await;
    assert_eq!(requeued.status, "queued");
    assert_eq!(requeued.available_at, after);
    assert!(requeued.lease_owner.is_none() && requeued.error_code.is_none());

    let spent = row(&db.pool, exhausted).await;
    assert_eq!(
        (spent.status.as_str(), spent.error_code.as_deref()),
        ("failed", Some(LEASE_EXPIRED_CODE))
    );
    assert_eq!(spent.finished_at, Some(after));
    let unsafe_row = row(&db.pool, risky).await;
    assert_eq!(
        (unsafe_row.status.as_str(), unsafe_row.error_code.as_deref()),
        ("failed", Some(LEASE_EXPIRED_UNSAFE_CODE))
    );
    assert_eq!(
        unsafe_row.error_message.as_deref(),
        Some("worker lease expired before the job finished")
    );
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_type_the_worker_does_not_implement_is_never_claimed_or_recovered() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let store = PgJobStore::new(db.pool.clone());
    let mine = types(&["system.self_test"]);
    let theirs = NewJob::new("market_data.gap_repair", t0())
        .insert(&db.pool)
        .await;

    assert!(
        store
            .claim_next("rust", t0(), LEASE, &mine)
            .await
            .unwrap()
            .is_none(),
        "a Python-only job type must be left for the Python worker"
    );
    assert_eq!(row(&db.pool, theirs).await.status, "queued");

    // the Python worker holds it, and its lease expires: the Rust worker must not touch it either
    let python_types = types(&["market_data.gap_repair"]);
    store
        .claim_next("python", t0(), LEASE, &python_types)
        .await
        .unwrap()
        .expect("claimed by Python");
    let after = t0() + chrono::TimeDelta::seconds(61);
    let recovered = store
        .recover_expired_leases(after, &mine, &mine)
        .await
        .unwrap();
    assert_eq!(recovered, Recovered::default());
    let untouched = row(&db.pool, theirs).await;
    assert_eq!(untouched.status, "running");
    assert_eq!(untouched.lease_owner.as_deref(), Some("python"));
    db.cleanup().await;
}

// -- ownership by payload (ADR-0097, slice 2.7c) --------------------------------------------------------------------

const BACKFILL: &str = "market_data.backfill";

fn canonical_coinbase_backfill() -> Value {
    serde_json::json!({
        "instrument_id": "00000000-0000-0000-0000-000000000001",
        "provider_id": "coinbase_exchange",
        "feed_id": "public_rest",
        "data_kind": "BAR",
        "timeframe_seconds": 60,
        "start_ns": 1,
        "end_ns": 2,
        "adjustment_mode": "RAW",
        "session_policy": "ALL_PROVIDER"
    })
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn only_a_coinbase_backfill_is_claimed_of_that_type() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let store = PgJobStore::new(db.pool.clone());
    let handled = types(&[BACKFILL]);
    let alpaca = NewJob::new(BACKFILL, t0())
        .payload(serde_json::json!({"provider_id": "alpaca"}))
        .insert(&db.pool)
        .await;
    let nameless = NewJob::new(BACKFILL, t0())
        .payload(serde_json::json!({"instrument_id": "x"}))
        .insert(&db.pool)
        .await;
    let numeric = NewJob::new(BACKFILL, t0())
        .payload(serde_json::json!({"provider_id": 7}))
        .insert(&db.pool)
        .await;
    assert!(
        store
            .claim_next("w", t0(), LEASE, &handled)
            .await
            .unwrap()
            .is_none(),
        "a backfill for another provider, or without one, is not this worker's"
    );
    let malformed_coinbase = NewJob::new(BACKFILL, t0())
        .priority(400)
        .payload(serde_json::json!({"provider_id": "coinbase_exchange"}))
        .insert(&db.pool)
        .await;
    let mut numeric_feed_payload = canonical_coinbase_backfill();
    numeric_feed_payload["feed_id"] = serde_json::json!(7);
    let numeric_feed = NewJob::new(BACKFILL, t0())
        .priority(410)
        .payload(numeric_feed_payload)
        .insert(&db.pool)
        .await;
    let mut string_timeframe_payload = canonical_coinbase_backfill();
    string_timeframe_payload["timeframe_seconds"] = serde_json::json!(" 60");
    let string_timeframe = NewJob::new(BACKFILL, t0())
        .priority(420)
        .payload(string_timeframe_payload)
        .insert(&db.pool)
        .await;
    let mut alternate_uuid_payload = canonical_coinbase_backfill();
    alternate_uuid_payload["instrument_id"] =
        serde_json::json!("{00000000-0000-0000-0000-000000000001}");
    let alternate_uuid = NewJob::new(BACKFILL, t0())
        .priority(430)
        .payload(alternate_uuid_payload)
        .insert(&db.pool)
        .await;
    let coinbase = NewJob::new(BACKFILL, t0())
        .priority(500)
        .payload(canonical_coinbase_backfill())
        .insert(&db.pool)
        .await;
    let claimed = store
        .claim_next("w", t0(), LEASE, &handled)
        .await
        .unwrap()
        .expect("the Coinbase backfill is claimed, however low its priority");
    assert_eq!(claimed.id, coinbase);
    for left in [
        alpaca,
        nameless,
        numeric,
        malformed_coinbase,
        numeric_feed,
        string_timeframe,
        alternate_uuid,
    ] {
        assert_eq!(row(&db.pool, left).await.status, "queued");
    }
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_type_without_a_rule_is_unaffected() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let store = PgJobStore::new(db.pool.clone());
    let id = NewJob::new("t.job", t0())
        .payload(serde_json::json!({"provider_id": "alpaca"}))
        .insert(&db.pool)
        .await;
    let claimed = store
        .claim_next("w", t0(), LEASE, &types(&["t.job"]))
        .await
        .unwrap()
        .expect("claimed");
    assert_eq!(claimed.id, id);
    db.cleanup().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn recovery_leaves_another_providers_running_backfill_alone() {
    let Some(db) = TestDb::new().await else {
        return;
    };
    let store = PgJobStore::new(db.pool.clone());
    let handled = types(&[BACKFILL]);
    let alpaca = NewJob::new(BACKFILL, t0())
        .payload(serde_json::json!({"provider_id": "alpaca"}))
        .insert(&db.pool)
        .await;
    let malformed_coinbase = NewJob::new(BACKFILL, t0())
        .payload(serde_json::json!({"provider_id": "coinbase_exchange"}))
        .insert(&db.pool)
        .await;
    let coinbase = NewJob::new(BACKFILL, t0())
        .payload(canonical_coinbase_backfill())
        .insert(&db.pool)
        .await;
    // both are running with an expired lease, as if two workers had died
    sqlx::query(
        "UPDATE jobs SET status = 'running', lease_owner = 'dead', lease_expires_at = $1, attempt_count = 1",
    )
    .bind(t0())
    .execute(&db.pool)
    .await
    .unwrap();
    let after = t0() + chrono::TimeDelta::seconds(61);
    let recovered = store
        .recover_expired_leases(after, &handled, &handled)
        .await
        .unwrap();
    assert_eq!(
        recovered,
        Recovered {
            requeued: 1,
            failed_closed: 0
        }
    );
    assert_eq!(row(&db.pool, coinbase).await.status, "queued");
    for id in [alpaca, malformed_coinbase] {
        let untouched = row(&db.pool, id).await;
        assert_eq!(untouched.status, "running", "the Python worker recovers it");
        assert_eq!(untouched.lease_owner.as_deref(), Some("dead"));
    }
    db.cleanup().await;
}
