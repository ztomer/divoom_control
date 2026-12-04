//! Unix seconds → a calendar date, through `jiff`.
//!
//! The hot-channel loop has to write down WHEN it fetched a gallery and WHEN
//! each of the gallery's files was made, because the open question — is the
//! "monthly best" category a sliding window? — is answered by diffing two
//! dated snapshots, not by a belief. The conversion used to be a hand-rolled
//! copy of Howard Hinnant's `civil_from_days`; it is `jiff::Timestamp` now
//! (DV.JIFFTIME, owner #876/#878: maintained crates over hand-rolled prior
//! art). The old algorithm survives only in the tests, as the oracle the
//! every-day sweep holds jiff to.

use std::time::{SystemTime, UNIX_EPOCH};

use jiff::Timestamp;

/// Now, in unix seconds.
#[must_use]
pub fn unix_seconds() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_secs())
}

/// The instant a unix timestamp names. Past jiff's range (year 9999) it is
/// `Timestamp::MAX` (late 9999-12-30 UTC): no caller passes such a value (they pass "now" or a
/// gallery file's creation date), and a clamped date beats a panic.
fn timestamp(unix_secs: u64) -> Timestamp {
    i64::try_from(unix_secs)
        .ok()
        .and_then(|s| Timestamp::from_second(s).ok())
        .unwrap_or(Timestamp::MAX)
}

/// The date part of a unix timestamp: `YYYY-MM-DD` (UTC).
#[must_use]
pub fn iso_date(unix_secs: u64) -> String {
    timestamp(unix_secs).strftime("%Y-%m-%d").to_string()
}

/// A whole timestamp: `YYYY-MM-DDTHH:MM:SSZ` (UTC).
#[must_use]
pub fn iso_timestamp(unix_secs: u64) -> String {
    timestamp(unix_secs)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
        .to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The pre-jiff implementation (Hinnant's `civil_from_days`), kept as the
    /// oracle: jiff must agree with what the snapshots already on disk say.
    fn hinnant_iso_timestamp(unix_secs: u64) -> String {
        let days = i64::try_from(unix_secs / 86_400).unwrap_or(i64::MAX);
        let z = days + 719_468;
        let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
        let doe = (z - era * 146_097).cast_unsigned();
        let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
        let y = i64::try_from(yoe).unwrap_or(0) + era * 400;
        let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
        let mp = (5 * doy + 2) / 153;
        let d = doy - (153 * mp + 2) / 5 + 1;
        let m = if mp < 10 { mp + 3 } else { mp - 9 };
        let year = if m <= 2 { y + 1 } else { y };
        let rest = unix_secs % 86_400;
        let (hour, minute, second) = (rest / 3600, (rest % 3600) / 60, rest % 60);
        format!("{year:04}-{m:02}-{d:02}T{hour:02}:{minute:02}:{second:02}Z")
    }

    #[test]
    fn every_day_from_1970_to_2100_matches_the_old_algorithm() {
        // 2101-01-01T00:00:00Z: the sweep covers every day of 1970..=2100.
        const END: u64 = 4_133_980_800;
        let mut day_start = 0;
        let mut days = 0_u32;
        while day_start < END {
            // Midnight, the last second of the day, and a mid-day time that
            // walks every hour/minute/second position over the sweep.
            let mid = day_start + (u64::from(days) * 7_919) % 86_400;
            for secs in [day_start, day_start + 86_399, mid] {
                let want = hinnant_iso_timestamp(secs);
                assert_eq!(iso_timestamp(secs), want, "unix {secs}");
                assert_eq!(iso_date(secs), want[..10], "unix {secs}");
            }
            day_start += 86_400;
            days += 1;
        }
        // 1970-01-01 ..= 2100-12-31 inclusive.
        assert_eq!(days, 47_847);
    }

    #[test]
    fn the_epoch_is_the_epoch() {
        assert_eq!(iso_date(0), "1970-01-01");
        assert_eq!(iso_timestamp(0), "1970-01-01T00:00:00Z");
    }

    #[test]
    fn a_known_date_is_the_date_the_calendar_says() {
        // 2026-02-16T07:04:56Z
        assert_eq!(iso_timestamp(1_771_225_496), "2026-02-16T07:04:56Z");
    }

    #[test]
    fn a_leap_day_is_a_leap_day() {
        // 2024-02-29T00:00:00Z
        assert_eq!(iso_date(1_709_164_800), "2024-02-29");
    }

    #[test]
    fn past_jiffs_range_is_clamped_not_a_panic() {
        // jiff's last instant sits a zone offset short of 9999-12-31 UTC.
        assert!(iso_timestamp(u64::MAX).starts_with("9999-12-"));
    }
}
