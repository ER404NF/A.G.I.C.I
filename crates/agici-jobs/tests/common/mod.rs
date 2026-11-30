//! A throwaway PostgreSQL schema holding a copy of the real `jobs` table (ADR-0091, "Verification").
//!
//! `CREATE TABLE ... (LIKE public.jobs INCLUDING ALL)` clones the migrated table's columns, defaults, check
//! constraint and indexes, so these tests run against the real schema, not a hand-copied one. Without a reachable
//! database the tests skip (a note on stderr), as the Python integration tests do. Where a database is expected
//! (CI's integration job), set `AGICI_REQUIRE_DB=1`: a missing one then fails the test instead of skipping it.

#![allow(dead_code)]

use agici_config::Settings;
use agici_jobs::pg::connect;
use chrono::{DateTime, Utc};
use serde_json::{Value, json};
use sqlx::{PgPool, Row};
use uuid::Uuid;

pub struct TestDb {
    pub pool: PgPool,
    admin: PgPool,
    schema: String,
}

/// Skip the test (a note on stderr), or fail it when a database is required (`AGICI_REQUIRE_DB`).
fn skip(reason: &str) -> Option<TestDb> {
    assert!(
        std::env::var_os("AGICI_REQUIRE_DB").is_none(),
        "AGICI_REQUIRE_DB is set but {reason}"
    );
    eprintln!("skipping: {reason}");
    None
}

impl TestDb {
    pub async fn new() -> Option<Self> {
        let mut settings = match Settings::load() {
            Ok(settings) => settings,
            Err(error) => return skip(&format!("no usable settings ({error})")),
        };
        // PGOPTIONS from the environment must not redirect the administrative connection
        settings.postgres.options.clear();
        let admin = match connect(&settings.postgres).await {
            Ok(pool) => pool,
            Err(error) => return skip(&format!("PostgreSQL not reachable ({error})")),
        };
        let schema = format!("t_{}", &Uuid::new_v4().simple().to_string()[..12]);
        // The schema name is generated here ("t_" and hex), never input, so these statements are audited.
        let create = |sql: String| sqlx::query(sqlx::AssertSqlSafe(sql));
        create(format!("CREATE SCHEMA \"{schema}\""))
            .execute(&admin)
            .await
            .ok()?;
        let cloned = create(format!(
            "CREATE TABLE \"{schema}\".jobs (LIKE public.jobs INCLUDING ALL)"
        ))
        .execute(&admin)
        .await;
        if let Err(error) = cloned {
            let _ = create(format!("DROP SCHEMA \"{schema}\" CASCADE"))
                .execute(&admin)
                .await;
            return skip(&format!(
                "public.jobs is not there to clone ({error}); run the migrations"
            ));
        }
        settings.postgres.options = vec![("search_path".into(), format!("{schema},public"))];
        let pool = connect(&settings.postgres).await.ok()?;
        Some(Self {
            pool,
            admin,
            schema,
        })
    }

    pub async fn cleanup(self) {
        self.pool.close().await;
        let drop = format!("DROP SCHEMA \"{}\" CASCADE", self.schema);
        let _ = sqlx::query(sqlx::AssertSqlSafe(drop))
            .execute(&self.admin)
            .await;
        self.admin.close().await;
    }
}

/// A job to insert. The defaults are the Python queue's: priority 100, three attempts, available now.
pub struct NewJob<'a> {
    pub job_type: &'a str,
    pub payload: Value,
    pub priority: i32,
    pub max_attempts: i32,
    pub available_at: DateTime<Utc>,
}

impl<'a> NewJob<'a> {
    pub fn new(job_type: &'a str, available_at: DateTime<Utc>) -> Self {
        Self {
            job_type,
            payload: json!({"message": "m"}),
            priority: 100,
            max_attempts: 3,
            available_at,
        }
    }

    pub fn priority(mut self, priority: i32) -> Self {
        self.priority = priority;
        self
    }

    pub fn max_attempts(mut self, max_attempts: i32) -> Self {
        self.max_attempts = max_attempts;
        self
    }

    pub fn payload(mut self, payload: Value) -> Self {
        self.payload = payload;
        self
    }

    pub async fn insert(self, pool: &PgPool) -> Uuid {
        let id = Uuid::new_v4();
        sqlx::query(
            "INSERT INTO jobs (id, job_type, status, priority, payload, attempt_count, max_attempts, available_at) \
             VALUES ($1, $2, 'queued', $3, $4, 0, $5, $6)",
        )
        .bind(id)
        .bind(self.job_type)
        .bind(self.priority)
        .bind(self.payload)
        .bind(self.max_attempts)
        .bind(self.available_at)
        .execute(pool)
        .await
        .expect("insert a job");
        id
    }
}

#[derive(Debug)]
pub struct Row_ {
    pub status: String,
    pub attempt_count: i32,
    pub lease_owner: Option<String>,
    pub lease_expires_at: Option<DateTime<Utc>>,
    pub available_at: DateTime<Utc>,
    pub error_code: Option<String>,
    pub error_message: Option<String>,
    pub result: Option<Value>,
    pub finished_at: Option<DateTime<Utc>>,
}

pub async fn row(pool: &PgPool, id: Uuid) -> Row_ {
    let row = sqlx::query(
        "SELECT status, attempt_count, lease_owner, lease_expires_at, available_at, error_code, \
                error_message, result, finished_at FROM jobs WHERE id = $1",
    )
    .bind(id)
    .fetch_one(pool)
    .await
    .expect("the job row");
    Row_ {
        status: row.get("status"),
        attempt_count: row.get("attempt_count"),
        lease_owner: row.get("lease_owner"),
        lease_expires_at: row.get("lease_expires_at"),
        available_at: row.get("available_at"),
        error_code: row.get("error_code"),
        error_message: row.get("error_message"),
        result: row.get("result"),
        finished_at: row.get("finished_at"),
    }
}

/// Poll until the job reaches `wanted` or five seconds pass.
pub async fn wait_for_status(pool: &PgPool, id: Uuid, wanted: &str) -> bool {
    for _ in 0..250 {
        if row(pool, id).await.status == wanted {
            return true;
        }
        tokio::time::sleep(std::time::Duration::from_millis(20)).await;
    }
    false
}
