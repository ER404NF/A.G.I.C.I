//! The Parquet bar store (ADR-0095): a Rust port of `marketdata/parquet_store.py` (writing, reading).
//!
//! Layout: `provider=P/feed=F/timeframe=T/year=YYYY/month=MM/bucket=BB/part-<sha16>.parquet`, one file per
//! partition. Writes go to `<root>/.tmp`, are read back and checked, hashed, and renamed to a content-addressed
//! name. Prices and volume are `decimal128(38,18)`; a value that cannot be held exactly is rejected, never rounded.
//! Compatible with the Python store in both directions; not byte-identical (writers embed their own metadata).
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use std::fmt;
use std::fs::{self, File};
use std::path::{Path, PathBuf};
use std::sync::Arc;

use arrow_array::{
    Array, ArrayRef, Decimal128Array, Int32Array, Int64Array, RecordBatch, StringArray,
};
use arrow_schema::{DataType, Field, Schema};
use arrow_select::concat::concat_batches;
use parquet::arrow::ArrowWriter;
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;
use parquet::basic::{Compression, ZstdLevel};
use parquet::file::properties::WriterProperties;
use sha2::{Digest, Sha256};

pub const SCHEMA_VERSION: i32 = 1;
pub const BUCKET_COUNT: u32 = 64;
pub const TMP_DIRNAME: &str = ".tmp";
const SCALE: i8 = 18;
const ROW_GROUP: usize = 131_072;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct StoreError(pub String);

impl fmt::Display for StoreError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for StoreError {}

fn err(message: impl Into<String>) -> StoreError {
    StoreError(message.into())
}

/// A canonical bar. Numbers are decimal text, exactly as they are held.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Bar {
    /// Lowercase canonical hyphenated UUID.
    pub instrument_id: String,
    pub provider_id: String,
    pub feed_id: String,
    pub quality: String,
    pub timeframe_seconds: i32,
    pub bar_start_ns: i64,
    pub bar_end_ns: i64,
    pub open: String,
    pub high: String,
    pub low: String,
    pub close: String,
    pub volume: String,
    pub vwap: Option<String>,
    pub trade_count: Option<i64>,
    pub adjustment_mode: String,
    pub aggregation_origin: String,
    pub session_kind: String,
    pub revision: i32,
    pub settlement_state: String,
    pub received_at_ns: i64,
    pub last_observed_at_ns: i64,
}

/// What `market_data_files` records for one published file (M4.59).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ManifestEntry {
    pub data_kind: String,
    pub provider_id: String,
    pub feed_id: String,
    pub timeframe_seconds: i32,
    pub partition_path: String,
    pub file_path: String,
    pub content_sha256: String,
    pub row_count: usize,
    pub min_event_ns: i64,
    pub max_event_ns: i64,
    pub schema_version: i32,
}

// -- decimals ---------------------------------------------------------------------------------------

/// The text as an integer count of 10^-18, exactly, or an error if that would round or overflow 38 digits.
fn to_scaled(text: &str) -> Result<i128, StoreError> {
    let bad = || {
        err(format!(
            "not a number that decimal128(38,18) holds exactly: {text:?}"
        ))
    };
    let (negative, rest) = text
        .strip_prefix('-')
        .map_or((false, text.strip_prefix('+').unwrap_or(text)), |r| {
            (true, r)
        });
    let (mantissa, exponent) = match rest.split_once(['e', 'E']) {
        Some((m, e)) => (m, e.parse::<i64>().map_err(|_| bad())?),
        None => (rest, 0),
    };
    let (int, frac) = mantissa.split_once('.').unwrap_or((mantissa, ""));
    if int.is_empty() && frac.is_empty()
        || !int.bytes().chain(frac.bytes()).all(|c| c.is_ascii_digit())
    {
        return Err(bad());
    }
    let mut digits: Vec<u8> = int.bytes().chain(frac.bytes()).collect();
    let mut power = exponent
        .checked_sub(i64::try_from(frac.len()).map_err(|_| bad())?)
        .and_then(|p| p.checked_add(i64::from(SCALE)))
        .ok_or_else(bad)?;
    while power < 0 {
        if digits.last() != Some(&b'0') {
            return Err(bad()); // would need rounding
        }
        digits.pop();
        power += 1;
    }
    let lead = digits.iter().take_while(|d| **d == b'0').count();
    digits.drain(..lead);
    let mut value: u128 = 0;
    for d in &digits {
        value = value
            .checked_mul(10)
            .and_then(|v| v.checked_add(u128::from(d - b'0')))
            .ok_or_else(bad)?;
    }
    if value != 0 {
        for _ in 0..power {
            value = value.checked_mul(10).ok_or_else(bad)?;
        }
    }
    if value >= 10_u128.pow(38) {
        return Err(bad());
    }
    let signed = i128::try_from(value).map_err(|_| bad())?;
    Ok(if negative { -signed } else { signed })
}

fn from_scaled(value: i128) -> String {
    let sign = if value < 0 { "-" } else { "" };
    let magnitude = value.unsigned_abs();
    let unit = 10_u128.pow(18);
    let (int, frac) = (magnitude / unit, magnitude % unit);
    if frac == 0 {
        format!("{sign}{int}")
    } else {
        let frac = format!("{frac:018}");
        format!("{sign}{int}.{}", frac.trim_end_matches('0'))
    }
}

// -- layout -----------------------------------------------------------------------------------------

fn uuid_bytes(text: &str) -> Option<[u8; 16]> {
    let hex: String = text.chars().filter(|c| *c != '-').collect();
    if text.len() != 36 || hex.len() != 32 {
        return None;
    }
    let mut out = [0_u8; 16];
    for (i, byte) in out.iter_mut().enumerate() {
        *byte = u8::from_str_radix(hex.get(2 * i..2 * i + 2)?, 16).ok()?;
    }
    Some(out)
}

/// A stable hash of the instrument id into one of 64 buckets, as two lowercase hex digits.
#[must_use]
pub fn instrument_bucket(instrument_id: &str) -> Option<String> {
    let digest = Sha256::digest(uuid_bytes(instrument_id)?);
    let value = u32::from(u16::from_be_bytes([digest[0], digest[1]])) % BUCKET_COUNT;
    Some(format!("{value:02x}"))
}

fn civil_year_month(seconds: i64) -> (i64, i64) {
    let z = seconds.div_euclid(86_400) + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    (yoe + era * 400 + i64::from(month <= 2), month)
}

fn safe_part(name: &str) -> bool {
    !name.is_empty() && !name.contains(['/', '\\', '\0']) && name != "." && name != ".."
}

/// `provider=P/feed=F/timeframe=T/year=YYYY/month=MM/bucket=BB` of a bar, or `None` if a name is unusable.
#[must_use]
pub fn partition_dir(bar: &Bar) -> Option<String> {
    if !safe_part(&bar.provider_id) || !safe_part(&bar.feed_id) {
        return None;
    }
    let (year, month) = civil_year_month(bar.bar_start_ns.div_euclid(1_000_000_000));
    Some(format!(
        "provider={}/feed={}/timeframe={}/year={year:04}/month={month:02}/bucket={}",
        bar.provider_id,
        bar.feed_id,
        bar.timeframe_seconds,
        instrument_bucket(&bar.instrument_id)?
    ))
}

// -- arrow ------------------------------------------------------------------------------------------

fn schema() -> Arc<Schema> {
    let dec = DataType::Decimal128(38, SCALE);
    let f = |name: &str, t: DataType, nullable: bool| Field::new(name, t, nullable);
    Arc::new(Schema::new(vec![
        f("instrument_id", DataType::Utf8, false),
        f("provider_id", DataType::Utf8, false),
        f("feed_id", DataType::Utf8, false),
        f("quality", DataType::Utf8, false),
        f("timeframe_seconds", DataType::Int32, false),
        f("bar_start_ns", DataType::Int64, false),
        f("bar_end_ns", DataType::Int64, false),
        f("open", dec.clone(), false),
        f("high", dec.clone(), false),
        f("low", dec.clone(), false),
        f("close", dec.clone(), false),
        f("volume", dec.clone(), false),
        f("vwap", dec, true),
        f("trade_count", DataType::Int64, true),
        f("adjustment_mode", DataType::Utf8, false),
        f("aggregation_origin", DataType::Utf8, false),
        f("session_kind", DataType::Utf8, false),
        f("revision", DataType::Int32, false),
        f("settlement_state", DataType::Utf8, false),
        f("received_at_ns", DataType::Int64, false),
        f("last_observed_at_ns", DataType::Int64, false),
    ]))
}

fn strings(bars: &[Bar], get: impl Fn(&Bar) -> &str) -> ArrayRef {
    Arc::new(StringArray::from(
        bars.iter().map(|b| get(b).to_string()).collect::<Vec<_>>(),
    ))
}

fn decimals(bars: &[Bar], get: impl Fn(&Bar) -> &str) -> Result<ArrayRef, StoreError> {
    let values: Result<Vec<i128>, StoreError> = bars.iter().map(|b| to_scaled(get(b))).collect();
    let array = Decimal128Array::from(values?)
        .with_precision_and_scale(38, SCALE)
        .map_err(|e| err(e.to_string()))?;
    Ok(Arc::new(array))
}

fn table(bars: &[Bar]) -> Result<RecordBatch, StoreError> {
    let vwap: Result<Vec<Option<i128>>, StoreError> = bars
        .iter()
        .map(|b| b.vwap.as_deref().map(to_scaled).transpose())
        .collect();
    let vwap = Decimal128Array::from(vwap?)
        .with_precision_and_scale(38, SCALE)
        .map_err(|e| err(e.to_string()))?;
    let columns: Vec<ArrayRef> = vec![
        strings(bars, |b| &b.instrument_id),
        strings(bars, |b| &b.provider_id),
        strings(bars, |b| &b.feed_id),
        strings(bars, |b| &b.quality),
        Arc::new(Int32Array::from(
            bars.iter().map(|b| b.timeframe_seconds).collect::<Vec<_>>(),
        )),
        Arc::new(Int64Array::from(
            bars.iter().map(|b| b.bar_start_ns).collect::<Vec<_>>(),
        )),
        Arc::new(Int64Array::from(
            bars.iter().map(|b| b.bar_end_ns).collect::<Vec<_>>(),
        )),
        decimals(bars, |b| &b.open)?,
        decimals(bars, |b| &b.high)?,
        decimals(bars, |b| &b.low)?,
        decimals(bars, |b| &b.close)?,
        decimals(bars, |b| &b.volume)?,
        Arc::new(vwap),
        Arc::new(Int64Array::from(
            bars.iter().map(|b| b.trade_count).collect::<Vec<_>>(),
        )),
        strings(bars, |b| &b.adjustment_mode),
        strings(bars, |b| &b.aggregation_origin),
        strings(bars, |b| &b.session_kind),
        Arc::new(Int32Array::from(
            bars.iter().map(|b| b.revision).collect::<Vec<_>>(),
        )),
        strings(bars, |b| &b.settlement_state),
        Arc::new(Int64Array::from(
            bars.iter().map(|b| b.received_at_ns).collect::<Vec<_>>(),
        )),
        Arc::new(Int64Array::from(
            bars.iter()
                .map(|b| b.last_observed_at_ns)
                .collect::<Vec<_>>(),
        )),
    ];
    RecordBatch::try_new(schema(), columns).map_err(|e| err(e.to_string()))
}

// -- revisions --------------------------------------------------------------------------------------

type LogicalKey = (String, String, String, i32, i64, String);

fn logical_key(bar: &Bar) -> LogicalKey {
    (
        bar.instrument_id.clone(),
        bar.provider_id.clone(),
        bar.feed_id.clone(),
        bar.timeframe_seconds,
        bar.bar_start_ns,
        bar.adjustment_mode.clone(),
    )
}

/// One bar per logical key: the highest revision, ties broken by the later observation (the first stays on a tie).
#[must_use]
pub fn latest_revisions(bars: Vec<Bar>) -> Vec<Bar> {
    let mut order: Vec<LogicalKey> = Vec::new();
    let mut latest: BTreeMap<LogicalKey, Bar> = BTreeMap::new();
    for bar in bars {
        let key = logical_key(&bar);
        match latest.get(&key) {
            None => {
                order.push(key.clone());
                latest.insert(key, bar);
            }
            Some(current)
                if (bar.revision, bar.last_observed_at_ns)
                    > (current.revision, current.last_observed_at_ns) =>
            {
                latest.insert(key, bar);
            }
            Some(_) => {}
        }
    }
    order
        .into_iter()
        .filter_map(|k| latest.remove(&k))
        .collect()
}

// -- writing ----------------------------------------------------------------------------------------

fn sha256_file(path: &Path) -> Result<String, StoreError> {
    let bytes = fs::read(path).map_err(|e| err(format!("cannot read {}: {e}", path.display())))?;
    Ok(Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect())
}

fn write_parquet(path: &Path, batch: &RecordBatch) -> Result<(), StoreError> {
    let properties = WriterProperties::builder()
        .set_compression(Compression::ZSTD(ZstdLevel::default()))
        .set_max_row_group_row_count(Some(ROW_GROUP))
        .build();
    let file = File::create(path).map_err(|e| err(e.to_string()))?;
    let mut writer = ArrowWriter::try_new(file, batch.schema(), Some(properties))
        .map_err(|e| err(e.to_string()))?;
    writer.write(batch).map_err(|e| err(e.to_string()))?;
    writer.close().map_err(|e| err(e.to_string()))?;
    Ok(())
}

fn read_batches(path: &Path) -> Result<Vec<RecordBatch>, StoreError> {
    let file = File::open(path).map_err(|e| err(format!("cannot open {}: {e}", path.display())))?;
    let reader = ParquetRecordBatchReaderBuilder::try_new(file)
        .and_then(ParquetRecordBatchReaderBuilder::build)
        .map_err(|e| err(format!("{}: {e}", path.display())))?;
    reader
        .collect::<Result<Vec<_>, _>>()
        .map_err(|e| err(e.to_string()))
}

fn validate(path: &Path, expected: &RecordBatch) -> Result<(), StoreError> {
    let batches = read_batches(path)?;
    let rows: usize = batches.iter().map(RecordBatch::num_rows).sum();
    if rows != expected.num_rows() {
        return Err(err("written file has the wrong row count"));
    }
    for batch in &batches {
        if batch.schema().fields() != expected.schema().fields() {
            return Err(err("written file does not match the bar schema"));
        }
    }
    let read = concat_batches(&expected.schema(), &batches).map_err(|e| err(e.to_string()))?;
    if &read != expected {
        return Err(err("written file does not read back identically"));
    }
    Ok(())
}

fn publish(root: &Path, directory: &str, mut bars: Vec<Bar>) -> Result<ManifestEntry, StoreError> {
    bars.sort_by(|a, b| {
        (&a.instrument_id, a.bar_start_ns, a.revision).cmp(&(
            &b.instrument_id,
            b.bar_start_ns,
            b.revision,
        ))
    });
    let batch = table(&bars)?;
    let tmp_dir = root.join(TMP_DIRNAME);
    fs::create_dir_all(&tmp_dir).map_err(|e| err(e.to_string()))?;
    let tmp = tmp_dir.join(format!("{}.parquet", uuid::Uuid::new_v4().simple()));
    let outcome = (|| -> Result<(String, PathBuf), StoreError> {
        write_parquet(&tmp, &batch)?;
        validate(&tmp, &batch)?;
        let digest = sha256_file(&tmp)?;
        let target_dir = root.join(directory);
        fs::create_dir_all(&target_dir).map_err(|e| err(e.to_string()))?;
        let target = target_dir.join(format!("part-{}.parquet", &digest[..16]));
        if target.exists() && sha256_file(&target)? == digest {
            fs::remove_file(&tmp).map_err(|e| err(e.to_string()))?; // an equivalent write already published it
        } else {
            fs::rename(&tmp, &target).map_err(|e| err(e.to_string()))?;
        }
        Ok((digest, target))
    })();
    let _ = fs::remove_file(&tmp);
    let (digest, target) = outcome?;
    let starts = bars.iter().map(|b| b.bar_start_ns);
    let first = &bars[0];
    Ok(ManifestEntry {
        data_kind: "bars".into(),
        provider_id: first.provider_id.clone(),
        feed_id: first.feed_id.clone(),
        timeframe_seconds: first.timeframe_seconds,
        partition_path: directory.to_string(),
        file_path: format!(
            "{directory}/{}",
            target
                .file_name()
                .and_then(|n| n.to_str())
                .unwrap_or_default()
        ),
        content_sha256: digest,
        row_count: bars.len(),
        min_event_ns: starts.clone().min().unwrap_or_default(),
        max_event_ns: starts.max().unwrap_or_default(),
        schema_version: SCHEMA_VERSION,
    })
}

/// Publish `bars`, one file per partition. Within the batch only the highest revision of each logical bar is kept.
///
/// # Errors
/// If a bar cannot be stored exactly, a name is unusable, or the file cannot be written and verified.
pub fn write_bars(root: &Path, bars: Vec<Bar>) -> Result<Vec<ManifestEntry>, StoreError> {
    let mut groups: BTreeMap<String, Vec<Bar>> = BTreeMap::new();
    for bar in latest_revisions(bars) {
        let directory = partition_dir(&bar)
            .ok_or_else(|| err("a provider, feed or instrument id is not usable in a path"))?;
        groups.entry(directory).or_default().push(bar);
    }
    groups
        .into_iter()
        .map(|(directory, group)| publish(root, &directory, group))
        .collect()
}

// -- reading ----------------------------------------------------------------------------------------

fn column<'a, T: 'static>(batch: &'a RecordBatch, name: &str) -> Result<&'a T, StoreError> {
    batch
        .column_by_name(name)
        .and_then(|c| c.as_any().downcast_ref::<T>())
        .ok_or_else(|| {
            err(format!(
                "column {name} is missing or has an unexpected type"
            ))
        })
}

fn rows(batch: &RecordBatch) -> Result<Vec<Bar>, StoreError> {
    let s = |n: &str| column::<StringArray>(batch, n);
    let i32c = |n: &str| column::<Int32Array>(batch, n);
    let i64c = |n: &str| column::<Int64Array>(batch, n);
    let d = |n: &str| column::<Decimal128Array>(batch, n);
    let (inst, prov, feed, qual) = (
        s("instrument_id")?,
        s("provider_id")?,
        s("feed_id")?,
        s("quality")?,
    );
    let (tf, start, end) = (
        i32c("timeframe_seconds")?,
        i64c("bar_start_ns")?,
        i64c("bar_end_ns")?,
    );
    let (open, high, low, close, volume, vwap) = (
        d("open")?,
        d("high")?,
        d("low")?,
        d("close")?,
        d("volume")?,
        d("vwap")?,
    );
    let (trades, adj, origin, session) = (
        i64c("trade_count")?,
        s("adjustment_mode")?,
        s("aggregation_origin")?,
        s("session_kind")?,
    );
    let (rev, settle, recv, seen) = (
        i32c("revision")?,
        s("settlement_state")?,
        i64c("received_at_ns")?,
        i64c("last_observed_at_ns")?,
    );
    Ok((0..batch.num_rows())
        .map(|r| Bar {
            instrument_id: inst.value(r).to_string(),
            provider_id: prov.value(r).to_string(),
            feed_id: feed.value(r).to_string(),
            quality: qual.value(r).to_string(),
            timeframe_seconds: tf.value(r),
            bar_start_ns: start.value(r),
            bar_end_ns: end.value(r),
            open: from_scaled(open.value(r)),
            high: from_scaled(high.value(r)),
            low: from_scaled(low.value(r)),
            close: from_scaled(close.value(r)),
            volume: from_scaled(volume.value(r)),
            vwap: (!vwap.is_null(r)).then(|| from_scaled(vwap.value(r))),
            trade_count: (!trades.is_null(r)).then(|| trades.value(r)),
            adjustment_mode: adj.value(r).to_string(),
            aggregation_origin: origin.value(r).to_string(),
            session_kind: session.value(r).to_string(),
            revision: rev.value(r),
            settlement_state: settle.value(r).to_string(),
            received_at_ns: recv.value(r),
            last_observed_at_ns: seen.value(r),
        })
        .collect())
}

fn sub_dirs(path: &Path, prefix: &str) -> Vec<PathBuf> {
    let Ok(entries) = fs::read_dir(path) else {
        return Vec::new();
    };
    let mut out: Vec<PathBuf> = entries
        .filter_map(Result::ok)
        .map(|e| e.path())
        .filter(|p| {
            p.is_dir()
                && p.file_name()
                    .and_then(|n| n.to_str())
                    .is_some_and(|n| n.starts_with(prefix))
        })
        .collect();
    out.sort();
    out
}

/// Bars with `start_ns <= bar_start_ns < end_ns` of one series, one per logical bar (the highest revision), ordered
/// by time.
///
/// # Errors
/// If a name is unusable or a file cannot be read.
#[allow(clippy::too_many_arguments)] // the parameters of the Python `read_bars`, one for one
pub fn read_bars(
    root: &Path,
    provider_id: &str,
    feed_id: &str,
    timeframe_seconds: i32,
    instrument_id: &str,
    start_ns: i64,
    end_ns: i64,
    adjustment_mode: &str,
) -> Result<Vec<Bar>, StoreError> {
    if !safe_part(provider_id) || !safe_part(feed_id) {
        return Err(err("a provider or feed name is not usable in a path"));
    }
    let bucket =
        instrument_bucket(instrument_id).ok_or_else(|| err("not a canonical instrument id"))?;
    let base = root.join(format!(
        "provider={provider_id}/feed={feed_id}/timeframe={timeframe_seconds}"
    ));
    let mut found = Vec::new();
    for year in sub_dirs(&base, "year=") {
        for month in sub_dirs(&year, "month=") {
            let folder = month.join(format!("bucket={bucket}"));
            let Ok(files) = fs::read_dir(&folder) else {
                continue;
            };
            let mut files: Vec<PathBuf> = files
                .filter_map(Result::ok)
                .map(|e| e.path())
                .filter(|p| p.extension().is_some_and(|x| x == "parquet"))
                .collect();
            files.sort();
            for file in files {
                for batch in read_batches(&file)? {
                    for bar in rows(&batch)? {
                        if bar.instrument_id == instrument_id
                            && bar.adjustment_mode == adjustment_mode
                            && (start_ns..end_ns).contains(&bar.bar_start_ns)
                        {
                            found.push(bar);
                        }
                    }
                }
            }
        }
    }
    let mut bars = latest_revisions(found);
    bars.sort_by_key(|b| b.bar_start_ns);
    Ok(bars)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decimals_are_exact_or_refused() {
        assert_eq!(to_scaled("1.5").unwrap(), 1_500_000_000_000_000_000);
        assert_eq!(to_scaled("1E+2").unwrap(), 100_000_000_000_000_000_000);
        assert_eq!(
            to_scaled("0.100000000000000000").unwrap(),
            100_000_000_000_000_000
        );
        assert_eq!(to_scaled("-0.25").unwrap(), -250_000_000_000_000_000);
        assert!(
            to_scaled("0.0000000000000000001").is_err(),
            "19 digits would round"
        );
        assert!(to_scaled("1e20").is_err(), "more than 38 digits");
        assert!(to_scaled("NaN").is_err() && to_scaled("").is_err() && to_scaled("1.").is_ok());
        assert_eq!(
            from_scaled(to_scaled("12.500000010000001").unwrap()),
            "12.500000010000001"
        );
        assert_eq!(from_scaled(0), "0");
        assert_eq!(from_scaled(-1), "-0.000000000000000001");
    }

    #[test]
    fn the_bucket_is_stable_and_two_hex_digits() {
        let b = instrument_bucket("11111111-1111-4111-8111-111111111111").unwrap();
        assert_eq!(b.len(), 2);
        assert_eq!(
            instrument_bucket("11111111-1111-4111-8111-111111111111").unwrap(),
            b
        );
        assert!(instrument_bucket("nope").is_none());
    }

    #[test]
    fn the_year_and_month_follow_utc() {
        assert_eq!(civil_year_month(1_767_225_600), (2026, 1));
        assert_eq!(civil_year_month(1_767_225_599), (2025, 12));
    }
}
