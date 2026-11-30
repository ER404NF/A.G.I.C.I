//! Raw provider artifacts (M4.54), the file half of `marketdata/raw_artifacts.py`: the body exactly as received,
//! gzip-compressed, under a content-addressed name, written atomically.

use std::fmt;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};

use chrono::{DateTime, Utc};
use flate2::Compression;
use flate2::write::GzEncoder;
use sha2::{Digest, Sha256};
use uuid::Uuid;

pub const RAW_SUBPATH: [&str; 2] = ["raw", "market_data"];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RawError(pub String);

impl fmt::Display for RawError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for RawError {}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Written {
    pub relative_path: String,
    pub content_sha256: String,
    pub raw_bytes: u64,
    pub stored_bytes: u64,
    /// `false` when the same answer was already on disk.
    pub created: bool,
}

fn plain_name(value: &str) -> bool {
    (1..=40).contains(&value.len())
        && value
            .bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'_')
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn gzip(body: &[u8]) -> Result<Vec<u8>, RawError> {
    // the gzip header carries no modification time, so the same body is the same bytes
    let mut encoder = GzEncoder::new(Vec::new(), Compression::best());
    encoder
        .write_all(body)
        .and_then(|()| encoder.finish())
        .map_err(|e| RawError(e.to_string()))
}

#[derive(Clone, Debug)]
pub struct RawArtifactStore {
    root: PathBuf,
}

impl RawArtifactStore {
    #[must_use]
    pub fn new(root: impl Into<PathBuf>) -> Self {
        Self { root: root.into() }
    }

    /// Store one `REST_BARS` answer received at `day`.
    ///
    /// # Errors
    /// For a provider or feed id that is not a plain lower-case name, or an I/O failure.
    pub fn write_rest_bars(
        &self,
        provider_id: &str,
        feed_id: &str,
        day: DateTime<Utc>,
        body: &[u8],
    ) -> Result<Written, RawError> {
        for (name, value) in [("provider", provider_id), ("feed", feed_id)] {
            if !plain_name(value) {
                return Err(RawError(format!(
                    "{name} id is not a plain lower-case name"
                )));
            }
        }
        let digest = hex(&Sha256::digest(body));
        let relative = format!(
            "rest_bars/provider={provider_id}/feed={feed_id}/date={}/{digest}.json.gz",
            day.date_naive()
        );
        let target = self.root.join(&relative);
        let compressed = gzip(body)?;
        let raw_bytes = body.len() as u64;
        let stored_bytes = compressed.len() as u64;
        if target
            .metadata()
            .is_ok_and(|m| m.is_file() && m.len() == stored_bytes)
        {
            return Ok(Written {
                relative_path: relative,
                content_sha256: digest,
                raw_bytes,
                stored_bytes,
                created: false,
            });
        }
        let directory = target
            .parent()
            .ok_or_else(|| RawError("no parent directory".into()))?;
        fs::create_dir_all(directory).map_err(|e| RawError(e.to_string()))?;
        let temp = directory.join(format!(".tmp-{}", Uuid::new_v4().simple()));
        let outcome = fs::write(&temp, &compressed)
            .and_then(|()| fs::rename(&temp, &target))
            .map_err(|e| RawError(e.to_string()));
        let _ = fs::remove_file(&temp);
        outcome?;
        Ok(Written {
            relative_path: relative,
            content_sha256: digest,
            raw_bytes,
            stored_bytes,
            created: true,
        })
    }

    #[must_use]
    pub fn root(&self) -> &Path {
        &self.root
    }
}
