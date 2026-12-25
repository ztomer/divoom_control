//! macOS Notification Center database access: candidate DB paths, the
//! delivered-date query, and binary-plist record parsing.
//!
//! Split out of `macos_notifications.rs` (500-LOC house limit) — this is the
//! "read the DB" half; `macos_notifications.rs` keeps the monitor loop/state
//! and device-forwarding.

use crate::protocol::ErrorCode;
use rusqlite::{Connection, OpenFlags};
use std::io::ErrorKind;
use std::path::{Path, PathBuf};

/// What the monitor asks at each poll.
const NEW_RECORDS: &str =
    "SELECT data, delivered_date FROM record WHERE delivered_date > ? ORDER BY delivered_date ASC";

/// Why the database gave no answer: the class a client branches on, and the
/// words a person reads.
#[derive(Debug)]
pub struct DbFault {
    pub code: ErrorCode,
    pub message: String,
}

impl DbFault {
    #[must_use]
    pub fn missing() -> Self {
        Self {
            code: ErrorCode::NotificationDbMissing,
            message: "macOS Notification Center DB not found".to_string(),
        }
    }

    /// `SQLite` says "unable to open database file" for a refusal, a missing
    /// file and a full descriptor table alike, so the system is asked which
    /// it is: only a refusal is a permission the person can grant.
    fn new(db_path: &Path, e: &rusqlite::Error) -> Self {
        match std::fs::File::open(db_path).map_err(|e| e.kind()) {
            Err(ErrorKind::PermissionDenied) => Self {
                code: ErrorCode::NotificationDbUnreadable,
                message: "macOS does not let divoomd read the notification database: \
                          it needs Full Disk Access"
                    .to_string(),
            },
            Err(ErrorKind::NotFound) => Self::missing(),
            _ => Self {
                code: ErrorCode::NotificationDbUnusable,
                message: format!("The notification database cannot be used: {e}"),
            },
        }
    }
}

/// Whether there is a file at `p`, a folder that may not be looked into
/// counted as one: "not found" would hide the permission it needs.
fn may_exist(p: &Path) -> bool {
    !matches!(p.try_exists(), Ok(false))
}

/// Locate the macOS Notification Center `SQLite` DB.
#[must_use]
pub fn find_notification_db_path() -> Option<PathBuf> {
    let home = crate::home::home()?;
    let user_dir = std::process::Command::new("getconf")
        .arg("DARWIN_USER_DIR")
        .output()
        .ok()
        .filter(|out| out.status.success())
        .map(|out| PathBuf::from(String::from_utf8_lossy(&out.stdout).trim()));
    database_in(user_dir.as_deref(), &home)
}

/// The place varies by macOS version and sandbox layout: `DARWIN_USER_DIR`
/// first, then the Group Containers path.
fn database_in(user_dir: Option<&Path>, home: &Path) -> Option<PathBuf> {
    let in_user_dir = [
        "com.apple.notificationcenter/db2/db",
        "com.apple.usernotifications/db2/db",
    ];
    user_dir
        .into_iter()
        .flat_map(|dir| in_user_dir.map(|rel| dir.join(rel)))
        .chain([home.join("Library/Group Containers/group.com.apple.usernoted/db2/db")])
        .find(|p| may_exist(p))
}

/// Check that the monitor can read `db_path`, and answer when its newest
/// notification was delivered (0 when there is none).
///
/// `SQLite` opens lazily, so the check prepares the monitor's own query and
/// reads the table it mirrors: a constant query passes on a file that is no
/// database at all.
///
/// # Errors
///
/// When the database cannot be opened, or is not one the monitor can read.
pub fn newest_delivered(db_path: &Path) -> Result<f64, DbFault> {
    let read = || {
        let conn = Connection::open_with_flags(db_path, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
        conn.prepare(NEW_RECORDS)?;
        conn.query_row("SELECT MAX(delivered_date) FROM record", [], |row| {
            row.get::<_, Option<f64>>(0)
        })
    };
    read()
        .map(Option::unwrap_or_default)
        .map_err(|e| DbFault::new(db_path, &e))
}

/// # Errors
///
/// When the notification database cannot be opened or queried. The fault's
/// code says whether macOS refused it (Full Disk Access has not been granted),
/// which is a state the caller reports rather than retries.
pub fn fetch_new_records(db_path: &Path, last_seen: f64) -> Result<Vec<(Vec<u8>, f64)>, DbFault> {
    let read = || {
        let conn = Connection::open_with_flags(db_path, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
        let mut stmt = conn.prepare(NEW_RECORDS)?;
        let rows = stmt.query_map([last_seen], |row| {
            Ok((row.get::<_, Vec<u8>>(0)?, row.get::<_, f64>(1)?))
        })?;
        Ok(rows.flatten().collect())
    };
    read().map_err(|e| DbFault::new(db_path, &e))
}

#[must_use]
pub fn parse_notification_record(raw: &[u8]) -> Option<(String, String, String)> {
    let val: plist::Value = plist::from_bytes(raw).ok()?;
    let dict = val.as_dictionary()?;

    let app = dict
        .get("app")
        .and_then(|v| v.as_string())
        .unwrap_or("")
        .to_string();

    let req = dict.get("req").and_then(|v| v.as_dictionary());
    let title = req
        .and_then(|d| d.get("titl"))
        .and_then(|v| v.as_string())
        .unwrap_or("")
        .to_string();
    let body = req
        .and_then(|d| d.get("body"))
        .and_then(|v| v.as_string())
        .unwrap_or("")
        .to_string();

    Some((app, title, body))
}

#[cfg(test)]
#[path = "notification_db_tests.rs"]
mod tests;
