//! Settings for the Rust services (ADR-0091), read where and how the Python `core/config.py` reads them.
//!
//! * the process environment first, then the repository-root `.env` (a minimal `KEY=VALUE` reader: comments and
//!   blank lines skipped, one layer of surrounding quotes removed, an optional `export ` prefix);
//! * the same names and defaults (`POSTGRES_*`, `WORKER_POLL_INTERVAL_SECONDS`, `JOB_LEASE_SECONDS`,
//!   `WORKER_SHUTDOWN_GRACE_SECONDS`);
//! * `POSTGRES_PASSWORD_FILE` relative to the repository root, and a missing or empty secret is an error at
//!   startup (M1.6.2), never an empty password;
//! * `PGOPTIONS` (`-c search_path=...`) is honored, which is how the Python tests point a process at a
//!   throwaway schema.
//!
//! The password never appears in `Debug` output.
#![forbid(unsafe_code)]

use std::collections::HashMap;
use std::fmt;
use std::path::{Path, PathBuf};
use std::time::Duration;

/// A setting that is missing, malformed or points at something that is not there.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConfigError(pub String);

impl fmt::Display for ConfigError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for ConfigError {}

fn error(message: impl Into<String>) -> ConfigError {
    ConfigError(message.into())
}

/// How to reach the database.
#[derive(Clone)]
pub struct PostgresSettings {
    pub host: String,
    pub port: u16,
    pub database: String,
    pub user: String,
    password: String,
    /// Session settings from `PGOPTIONS`, for example `("search_path", "t_abc,public")`.
    pub options: Vec<(String, String)>,
}

impl PostgresSettings {
    #[must_use]
    pub fn password(&self) -> &str {
        &self.password
    }
}

impl fmt::Debug for PostgresSettings {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("PostgresSettings")
            .field("host", &self.host)
            .field("port", &self.port)
            .field("database", &self.database)
            .field("user", &self.user)
            .field("password", &"<redacted>")
            .field("options", &self.options)
            .finish()
    }
}

/// The worker's timing (M1.15, M1.40).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct WorkerSettings {
    pub poll_interval: Duration,
    pub lease: Duration,
    pub shutdown_grace: Duration,
    /// How often an expired lease is looked for. A constant in the Python worker too.
    pub recovery_interval: Duration,
}

/// Where market data lives and how much of it may be kept (`DATA_ROOT`, `MARKET_DATA_MAX_LOCAL_GB`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct MarketDataSettings {
    /// Relative paths start at the repository root, as in Python.
    pub data_root: PathBuf,
    pub max_local_gb: i64,
}

#[derive(Clone, Debug)]
pub struct Settings {
    pub market_data: MarketDataSettings,
    pub postgres: PostgresSettings,
    pub worker: WorkerSettings,
}

impl Settings {
    /// Settings from the real environment and the repository's `.env`.
    ///
    /// # Errors
    /// If the repository root cannot be found, a value does not parse, or the password file is missing or empty.
    pub fn load() -> Result<Self, ConfigError> {
        let root = find_repo_root()?;
        let dotenv = read_dotenv(&root.join(".env"));
        let options = std::env::var("PGOPTIONS")
            .map(|raw| parse_pg_options(&raw))
            .unwrap_or_default();
        Self::from_sources(&|key| std::env::var(key).ok(), &dotenv, &root, options)
    }

    /// Settings from explicit sources (the environment lookup, the parsed `.env`, the repository root).
    ///
    /// # Errors
    /// As [`Settings::load`].
    pub fn from_sources(
        env: &dyn Fn(&str) -> Option<String>,
        dotenv: &HashMap<String, String>,
        root: &Path,
        options: Vec<(String, String)>,
    ) -> Result<Self, ConfigError> {
        let lookup = |key: &str| env(key).or_else(|| dotenv.get(key).cloned());

        let port = match lookup("POSTGRES_PORT") {
            Some(raw) => raw
                .trim()
                .parse::<u16>()
                .map_err(|_| error(format!("POSTGRES_PORT is not a port number: {raw:?}")))?,
            None => 5432,
        };

        let password_file = match lookup("POSTGRES_PASSWORD_FILE") {
            Some(raw) if !raw.trim().is_empty() => resolve(root, raw.trim()),
            _ => root.join("secrets").join("postgres_password"),
        };
        let password = read_secret(&password_file)?;

        let seconds = |key: &str, default: f64| -> Result<Duration, ConfigError> {
            let Some(raw) = lookup(key) else {
                return Ok(Duration::from_secs_f64(default));
            };
            let value: f64 = raw
                .trim()
                .parse()
                .map_err(|_| error(format!("{key} is not a number: {raw:?}")))?;
            if value.is_finite() && value > 0.0 {
                Ok(Duration::from_secs_f64(value))
            } else {
                Err(error(format!("{key} must be greater than zero: {raw:?}")))
            }
        };

        let max_local_gb = match lookup("MARKET_DATA_MAX_LOCAL_GB") {
            Some(raw) => raw
                .trim()
                .parse::<i64>()
                .ok()
                .filter(|gb| *gb > 0)
                .ok_or_else(|| {
                    error(format!(
                        "MARKET_DATA_MAX_LOCAL_GB must be a whole number above zero: {raw:?}"
                    ))
                })?,
            None => 50,
        };
        let data_root = match lookup("DATA_ROOT") {
            Some(raw) if !raw.trim().is_empty() => resolve(root, raw.trim()),
            _ => root.join("data"),
        };

        Ok(Self {
            market_data: MarketDataSettings {
                data_root,
                max_local_gb,
            },
            postgres: PostgresSettings {
                host: lookup("POSTGRES_HOST").unwrap_or_else(|| "127.0.0.1".into()),
                port,
                database: lookup("POSTGRES_DB").unwrap_or_else(|| "trading_platform".into()),
                user: lookup("POSTGRES_USER").unwrap_or_else(|| "trading_platform".into()),
                password,
                options,
            },
            worker: WorkerSettings {
                poll_interval: seconds("WORKER_POLL_INTERVAL_SECONDS", 1.0)?,
                lease: seconds("JOB_LEASE_SECONDS", 60.0)?,
                shutdown_grace: seconds("WORKER_SHUTDOWN_GRACE_SECONDS", 10.0)?,
                recovery_interval: Duration::from_secs(30),
            },
        })
    }
}

/// A path as `.env` writes it: absolute stays, relative starts at the repository root.
fn resolve(root: &Path, raw: &str) -> PathBuf {
    let path = Path::new(raw);
    if path.is_absolute() {
        path.to_path_buf()
    } else {
        root.join(path)
    }
}

fn read_secret(path: &Path) -> Result<String, ConfigError> {
    if !path.is_file() {
        return Err(error(format!(
            "POSTGRES_PASSWORD_FILE does not exist: {}",
            path.display()
        )));
    }
    let content = std::fs::read_to_string(path).map_err(|e| {
        error(format!(
            "POSTGRES_PASSWORD_FILE cannot be read: {} ({e})",
            path.display()
        ))
    })?;
    let secret = content.trim();
    if secret.is_empty() {
        return Err(error(format!(
            "POSTGRES_PASSWORD_FILE is empty: {}",
            path.display()
        )));
    }
    Ok(secret.to_string())
}

/// The repository root: `AGICI_REPO_ROOT` if set, otherwise the nearest ancestor of the working directory that
/// holds both `.env.example` and `apps/`.
///
/// # Errors
/// If neither finds a root.
pub fn find_repo_root() -> Result<PathBuf, ConfigError> {
    if let Ok(explicit) = std::env::var("AGICI_REPO_ROOT") {
        return Ok(PathBuf::from(explicit));
    }
    let start = std::env::current_dir().map_err(|e| error(format!("no working directory: {e}")))?;
    start
        .ancestors()
        .find(|dir| dir.join(".env.example").is_file() && dir.join("apps").is_dir())
        .map(Path::to_path_buf)
        .ok_or_else(|| {
            error("repository root not found (no ancestor has .env.example and apps/); set AGICI_REPO_ROOT")
        })
}

/// A minimal `KEY=VALUE` reader: comments and blank lines skipped, one layer of matching quotes removed, an
/// optional `export ` prefix dropped. An unreadable file reads as empty, as in the Python reader.
#[must_use]
pub fn read_dotenv(path: &Path) -> HashMap<String, String> {
    std::fs::read_to_string(path)
        .map(|text| parse_dotenv(&text))
        .unwrap_or_default()
}

#[must_use]
pub fn parse_dotenv(text: &str) -> HashMap<String, String> {
    let mut values = HashMap::new();
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            continue;
        };
        let mut value = value.trim();
        let bytes = value.as_bytes();
        if bytes.len() >= 2
            && bytes[0] == bytes[bytes.len() - 1]
            && matches!(bytes[0], b'"' | b'\'')
        {
            value = &value[1..value.len() - 1];
        }
        let key = key.trim();
        let key = key.strip_prefix("export ").map_or(key, str::trim);
        values.insert(key.to_string(), value.to_string());
    }
    values
}

/// libpq's `PGOPTIONS`: `-c key=value` pairs (also `-ckey=value` and `--key=value`).
#[must_use]
pub fn parse_pg_options(raw: &str) -> Vec<(String, String)> {
    let mut pairs = Vec::new();
    let mut tokens = raw.split_whitespace();
    while let Some(token) = tokens.next() {
        let setting = if token == "-c" {
            tokens.next()
        } else {
            token
                .strip_prefix("-c")
                .or_else(|| token.strip_prefix("--"))
        };
        if let Some((key, value)) = setting.and_then(|s| s.split_once('=')) {
            pairs.push((key.to_string(), value.to_string()));
        }
    }
    pairs
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Sandbox {
        root: PathBuf,
    }

    impl Sandbox {
        fn new(name: &str) -> Self {
            let root =
                std::env::temp_dir().join(format!("agici-config-{name}-{}", std::process::id()));
            std::fs::create_dir_all(root.join("secrets")).unwrap();
            Self { root }
        }
        fn secret(&self, name: &str, content: &str) {
            std::fs::write(self.root.join("secrets").join(name), content).unwrap();
        }
    }

    impl Drop for Sandbox {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.root);
        }
    }

    fn load(
        sandbox: &Sandbox,
        env: &[(&str, &str)],
        dotenv: &[(&str, &str)],
    ) -> Result<Settings, ConfigError> {
        let env: HashMap<String, String> = env
            .iter()
            .map(|(k, v)| ((*k).to_string(), (*v).to_string()))
            .collect();
        let dotenv: HashMap<String, String> = dotenv
            .iter()
            .map(|(k, v)| ((*k).to_string(), (*v).to_string()))
            .collect();
        Settings::from_sources(
            &|key| env.get(key).cloned(),
            &dotenv,
            &sandbox.root,
            Vec::new(),
        )
    }

    #[test]
    fn the_defaults_match_the_python_settings() {
        let sandbox = Sandbox::new("defaults");
        sandbox.secret("postgres_password", "  s3cret \n");
        let settings = load(&sandbox, &[], &[]).unwrap();
        assert_eq!(settings.postgres.host, "127.0.0.1");
        assert_eq!(settings.postgres.port, 5432);
        assert_eq!(settings.postgres.database, "trading_platform");
        assert_eq!(settings.postgres.user, "trading_platform");
        assert_eq!(
            settings.postgres.password(),
            "s3cret",
            "the secret is trimmed"
        );
        assert_eq!(settings.worker.poll_interval, Duration::from_secs(1));
        assert_eq!(settings.worker.lease, Duration::from_secs(60));
        assert_eq!(settings.worker.shutdown_grace, Duration::from_secs(10));
        assert_eq!(settings.worker.recovery_interval, Duration::from_secs(30));
    }

    #[test]
    fn the_environment_beats_the_dotenv_file() {
        let sandbox = Sandbox::new("precedence");
        sandbox.secret("postgres_password", "x");
        let settings = load(
            &sandbox,
            &[("POSTGRES_HOST", "from-env"), ("JOB_LEASE_SECONDS", "0.3")],
            &[
                ("POSTGRES_HOST", "from-dotenv"),
                ("POSTGRES_DB", "from-dotenv"),
                ("JOB_LEASE_SECONDS", "99"),
            ],
        )
        .unwrap();
        assert_eq!(settings.postgres.host, "from-env");
        assert_eq!(settings.postgres.database, "from-dotenv");
        assert_eq!(settings.worker.lease, Duration::from_millis(300));
    }

    #[test]
    fn a_relative_password_file_starts_at_the_repository_root() {
        let sandbox = Sandbox::new("relative");
        sandbox.secret("postgres_password.local", "local-secret");
        let settings = load(
            &sandbox,
            &[],
            &[(
                "POSTGRES_PASSWORD_FILE",
                "./secrets/postgres_password.local",
            )],
        )
        .unwrap();
        assert_eq!(settings.postgres.password(), "local-secret");
    }

    #[test]
    fn a_missing_or_empty_secret_is_a_startup_error_never_an_empty_password() {
        let sandbox = Sandbox::new("secret");
        let missing = load(&sandbox, &[], &[]).unwrap_err();
        assert!(missing.0.contains("does not exist"), "{missing}");
        sandbox.secret("postgres_password", "  \n");
        let empty = load(&sandbox, &[], &[]).unwrap_err();
        assert!(empty.0.contains("is empty"), "{empty}");
    }

    #[test]
    fn bad_numbers_name_their_setting() {
        let sandbox = Sandbox::new("numbers");
        sandbox.secret("postgres_password", "x");
        for (key, value) in [
            ("POSTGRES_PORT", "http"),
            ("POSTGRES_PORT", "70000"),
            ("JOB_LEASE_SECONDS", "0"),
            ("JOB_LEASE_SECONDS", "-5"),
            ("WORKER_POLL_INTERVAL_SECONDS", "soon"),
            ("WORKER_SHUTDOWN_GRACE_SECONDS", "inf"),
        ] {
            let failure = load(&sandbox, &[(key, value)], &[]).unwrap_err();
            assert!(failure.0.contains(key), "{key}={value}: {failure}");
        }
    }

    #[test]
    fn the_password_never_shows_in_debug_output() {
        let sandbox = Sandbox::new("debug");
        sandbox.secret("postgres_password", "hunter2");
        let settings = load(&sandbox, &[], &[]).unwrap();
        let printed = format!("{settings:?}");
        assert!(!printed.contains("hunter2"), "{printed}");
        assert!(printed.contains("<redacted>"));
    }

    #[test]
    fn the_dotenv_reader_reads_what_the_python_reader_reads() {
        let parsed = parse_dotenv(
            "# a comment\n\nPOSTGRES_HOST=db.local\nexport POSTGRES_DB=\"quoted\"\nNAME='single'\nEMPTY=\nNOEQUALS\n  SPACED = value  \n",
        );
        assert_eq!(parsed["POSTGRES_HOST"], "db.local");
        assert_eq!(parsed["POSTGRES_DB"], "quoted");
        assert_eq!(parsed["NAME"], "single");
        assert_eq!(parsed["EMPTY"], "");
        assert_eq!(parsed["SPACED"], "value");
        assert!(!parsed.contains_key("NOEQUALS"));
    }

    #[test]
    fn pgoptions_is_read_the_way_libpq_reads_it() {
        assert_eq!(
            parse_pg_options("-c search_path=t_abc,public -c statement_timeout=5000"),
            [
                ("search_path".into(), "t_abc,public".into()),
                ("statement_timeout".into(), "5000".into())
            ]
        );
        assert_eq!(
            parse_pg_options("-csearch_path=x --work_mem=4MB"),
            [
                ("search_path".into(), "x".into()),
                ("work_mem".into(), "4MB".into())
            ]
        );
        assert!(parse_pg_options("").is_empty());
    }
}
