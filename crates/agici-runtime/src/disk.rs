//! The local disk budget of the market-data store (M4.145), a port of `marketdata/disk.py`. The cap is an
//! application quota on the Parquet tree, not the filesystem's capacity.

use std::fs;
use std::path::{Path, PathBuf};

pub const WARN_FRACTION: f64 = 0.85;
pub const PAUSE_FRACTION: f64 = 1.0;
const GIB: f64 = 1_073_741_824.0;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DiskLevel {
    Ok,
    Warning,
    Full,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct DiskReport {
    pub used_bytes: u64,
    pub cap_bytes: u64,
}

impl DiskReport {
    #[must_use]
    #[allow(clippy::cast_precision_loss)]
    pub fn fraction(&self) -> f64 {
        self.used_bytes as f64 / self.cap_bytes as f64
    }

    #[must_use]
    pub fn level(&self) -> DiskLevel {
        let fraction = self.fraction();
        if fraction >= PAUSE_FRACTION {
            DiskLevel::Full
        } else if fraction >= WARN_FRACTION {
            DiskLevel::Warning
        } else {
            DiskLevel::Ok
        }
    }

    /// `"0.00 GiB of 50 GiB cap (0.0%)"`, as Python formats it.
    #[must_use]
    #[allow(clippy::cast_precision_loss)]
    pub fn describe(&self) -> String {
        format!(
            "{:.2} GiB of {:.0} GiB cap ({:.1}%)",
            self.used_bytes as f64 / GIB,
            self.cap_bytes as f64 / GIB,
            self.fraction() * 100.0
        )
    }
}

/// Total size of every regular file under `root` (0 when it does not exist). A file that vanishes mid-walk is not
/// counted; symbolic links are not followed.
#[must_use]
pub fn directory_size_bytes(root: &Path) -> u64 {
    let mut total = 0_u64;
    let mut pending: Vec<PathBuf> = vec![root.to_path_buf()];
    while let Some(current) = pending.pop() {
        let Ok(entries) = fs::read_dir(&current) else {
            continue;
        };
        for entry in entries.flatten() {
            let Ok(kind) = entry.file_type() else {
                continue;
            };
            if kind.is_dir() {
                pending.push(entry.path());
            } else if kind.is_file()
                && let Ok(meta) = entry.metadata()
            {
                total += meta.len();
            }
        }
    }
    total
}

/// # Errors
/// If `max_local_gb` is not positive.
pub fn disk_report(root: &Path, max_local_gb: i64) -> Result<DiskReport, String> {
    let gb = u64::try_from(max_local_gb)
        .ok()
        .filter(|gb| *gb > 0)
        .ok_or_else(|| "max_local_gb must be positive".to_string())?;
    Ok(DiskReport {
        used_bytes: directory_size_bytes(root),
        cap_bytes: gb.saturating_mul(1_073_741_824),
    })
}

/// `None` while a backfill may continue; otherwise the plain-language reason it must stop.
///
/// # Errors
/// If `max_local_gb` is not positive.
pub fn backfill_pause_reason(root: &Path, max_local_gb: i64) -> Result<Option<String>, String> {
    let report = disk_report(root, max_local_gb)?;
    Ok((report.level() == DiskLevel::Full).then(|| {
        format!(
            "market-data store is at its local disk cap: {}; raise MARKET_DATA_MAX_LOCAL_GB or free space, \
             then run the backfill again",
            report.describe()
        )
    }))
}
