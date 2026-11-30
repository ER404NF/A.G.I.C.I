//! Proleptic Gregorian calendar arithmetic over the range Python's `datetime` supports (years 1-9999).

const SECONDS_PER_DAY: i64 = 86_400;
pub(crate) const MICROS_PER_SECOND: i64 = 1_000_000;

pub(crate) const fn is_leap(year: i64) -> bool {
    year % 4 == 0 && (year % 100 != 0 || year % 400 == 0)
}

pub(crate) const fn days_in_month(year: i64, month: i64) -> i64 {
    match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => {
            if is_leap(year) {
                29
            } else {
                28
            }
        }
        _ => 0,
    }
}

/// Days from 1970-01-01 to the given civil date (Howard Hinnant's `days_from_civil`).
pub(crate) const fn days_from_civil(year: i64, month: i64, day: i64) -> i64 {
    let y = if month <= 2 { year - 1 } else { year };
    let era = (if y >= 0 { y } else { y - 399 }) / 400;
    let year_of_era = y - era * 400;
    let month_index = (month + 9) % 12;
    let day_of_year = (153 * month_index + 2) / 5 + day - 1;
    let day_of_era = year_of_era * 365 + year_of_era / 4 - year_of_era / 100 + day_of_year;
    era * 146_097 + day_of_era - 719_468
}

/// The earliest and latest UTC instants a Python `datetime` can hold, in microseconds since the epoch.
pub(crate) const MIN_UTC_MICROS: i64 =
    days_from_civil(1, 1, 1) * SECONDS_PER_DAY * MICROS_PER_SECOND;
pub(crate) const MAX_UTC_MICROS: i64 =
    (days_from_civil(9999, 12, 31) * SECONDS_PER_DAY + SECONDS_PER_DAY - 1) * MICROS_PER_SECOND
        + (MICROS_PER_SECOND - 1);

/// 1990-01-01T00:00:00Z: anything earlier is flagged implausible.
pub(crate) const EARLIEST_PLAUSIBLE_MICROS: i64 =
    days_from_civil(1990, 1, 1) * SECONDS_PER_DAY * MICROS_PER_SECOND;

/// The wall-clock fields of a time with no zone applied.
#[derive(Clone, Copy, Debug)]
pub(crate) struct Local {
    pub year: i64,
    pub month: i64,
    pub day: i64,
    pub hour: i64,
    pub minute: i64,
    pub second: i64,
    pub micro: i64,
}

impl Local {
    /// Whether the fields name a real date and time that Python's `datetime` accepts.
    pub(crate) fn is_valid(&self) -> bool {
        (1..=9999).contains(&self.year)
            && (1..=12).contains(&self.month)
            && self.day >= 1
            && self.day <= days_in_month(self.year, self.month)
            && self.hour >= 0
            && self.hour <= 23
            && self.minute >= 0
            && self.minute <= 59
            && self.second >= 0
            && self.second <= 59
            && self.micro >= 0
            && self.micro <= 999_999
    }

    /// Microseconds since the epoch, reading the fields as if they were UTC.
    pub(crate) const fn epoch_micros(&self) -> i64 {
        let seconds = days_from_civil(self.year, self.month, self.day) * SECONDS_PER_DAY
            + self.hour * 3600
            + self.minute * 60
            + self.second;
        seconds * MICROS_PER_SECOND + self.micro
    }
}
