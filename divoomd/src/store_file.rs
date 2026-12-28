//! A settings file that is never lost to a bad read (DV.DAMAGEDSTORES).
//!
//! Every store used to read "missing", "damaged" and "not readable" as the
//! same thing, nothing saved, and the next write went over whatever was
//! there. They are four states here:
//!
//! - MISSING: nothing was saved. Start with the default.
//! - GOOD: the file holds what its shape says.
//! - DAMAGED: the bytes were read and are not that. The file is renamed to
//!   `<name>.damaged-<UTC time>.json`, never over an earlier one, and the
//!   program starts with the default. The log names both files.
//! - BLOCKED: the file could not be read (permission, disk), or a damaged one
//!   could not be put aside. It is left as it is, and a change is refused with
//!   the reason.
//!
//! A CHANGE is made to what is on the disk at that moment, under one lock per
//! folder, because the page and the daemon write some of these files both. The
//! lock is `flock`, as for the app's single instance and the daemon's socket.
//! A read takes no lock: every write is a rename of a whole file.
//!
//! `divoom_gui/store_file.py` is the same rules for the app. `config.ini` is no
//! store, but it is changed under the same lock, by [`change_text`] here and
//! by `divoom_lib/settings_file.py` in the app.

use serde::Serialize;
use serde_json::Value;
use std::collections::HashMap;
use std::fs::{File, OpenOptions, TryLockError};
use std::io::ErrorKind;
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::sync::{Mutex, PoisonError};
use std::time::{Duration, Instant};

/// The lock every change in a folder takes, in the app too.
const LOCK_NAME: &str = ".stores.lock";

/// How long a change waits for another program's. A write takes milliseconds,
/// so a lock held for this long belongs to a program that hangs, and waiting
/// on would hang the daemon with it.
const PATIENCE: Duration = Duration::from_secs(5);

/// What a store file held when it was read.
#[derive(Debug, PartialEq, Eq)]
pub enum Held<T> {
    Missing,
    Good(T),
    /// It was damaged, and is kept under this path now.
    PutAside(PathBuf),
    /// It is left as it is, for this reason.
    Blocked(String),
}

impl<T> Held<T> {
    /// The value, when the file held one.
    pub fn good(self) -> Option<T> {
        match self {
            Self::Good(value) => Some(value),
            _ => None,
        }
    }
}

/// Reads a store's bytes into its value, or says why they are not one. The
/// reason goes to the log, so it never quotes the file: a store can hold a
/// Wi-Fi panel's token.
pub type Parse<T> = fn(&[u8]) -> Result<T, String>;

/// `bytes` as JSON; the reason names the place and not the text.
///
/// # Errors
///
/// When they are not JSON.
pub fn json(bytes: &[u8]) -> Result<Value, String> {
    serde_json::from_slice(bytes)
        .map_err(|e| format!("not JSON at line {}, column {}", e.line(), e.column()))
}

/// Read the store at `path`. A damaged one is put aside on the way.
pub fn load<T>(path: &Path, parse: Parse<T>) -> Held<T> {
    let held = match read(path, parse) {
        Read::Missing => Held::Missing,
        Read::Good(value) => Held::Good(value),
        Read::Blocked(why) => Held::Blocked(why),
        // Read again under the lock: another program may have put it aside
        // and written a good one since.
        Read::Damaged(why) => match lock(path, PATIENCE) {
            Ok(_lock) => settle(path, parse),
            Err(e) => Held::Blocked(format!("{} is damaged ({why}) and {e}", path.display())),
        },
    };
    say(path, &held);
    held
}

/// Change the store at `path`: `edit` gets what is on the disk now (`None`
/// when nothing good is) and returns what to write, or `None` to write
/// nothing. The value written.
///
/// `edit` must not read or change another store: the lock is the folder's.
///
/// # Errors
///
/// When the file is blocked, the lock is not to be had, or the write fails.
/// The file is then as it was.
pub fn change<T: Serialize>(
    path: &Path,
    parse: Parse<T>,
    edit: impl FnOnce(Option<T>) -> Option<T>,
) -> Result<Option<T>, String> {
    let _lock = lock(path, PATIENCE)?;
    let held = settle(path, parse);
    say(path, &held);
    let now = match held {
        Held::Blocked(why) => return Err(why),
        held => held.good(),
    };
    let Some(value) = edit(now) else {
        return Ok(None);
    };
    let text = serde_json::to_string_pretty(&value)
        .map_err(|e| format!("cannot write {}: {e}", path.display()))?;
    crate::private_file::write_private(path, &text)?;
    Ok(Some(value))
}

/// Write `edit(the text at path now)`, private and whole, under the folder's
/// lock. A missing file is an empty text.
///
/// A file that cannot be read, or is not text, is left as it is: taken for an
/// empty one, the write would go over everything it holds.
///
/// `edit` must not change a file of this folder itself: the lock is held.
///
/// # Errors
///
/// When the file cannot be read, locked or written; it is then as it was.
pub fn change_text(path: &Path, edit: impl FnOnce(&str) -> String) -> Result<(), String> {
    let _lock = lock(path, PATIENCE)?;
    let now = match std::fs::read_to_string(path) {
        Ok(text) => text,
        Err(e) if e.kind() == ErrorKind::NotFound => String::new(),
        Err(e) => {
            return Err(format!(
                "{} cannot be read, and is not written over: {e}",
                path.display()
            ))
        }
    };
    crate::private_file::write_private(path, &edit(&now))
}

/// Whether a damaged copy of `path` is kept beside it: what the store holds
/// now may be less than what it held.
#[must_use]
pub fn was_damaged(path: &Path) -> bool {
    !damaged_copies(path).is_empty()
}

/// The damaged copies of `path` kept beside it, the oldest first.
#[must_use]
pub fn damaged_copies(path: &Path) -> Vec<PathBuf> {
    let (Some(dir), Some(stem)) = (path.parent(), path.file_stem()) else {
        return Vec::new();
    };
    let start = format!("{}.damaged-", stem.to_string_lossy());
    let entries = std::fs::read_dir(dir).into_iter().flatten().flatten();
    let mut kept: Vec<PathBuf> = entries
        .filter(|entry| entry.file_name().to_string_lossy().starts_with(&start))
        .map(|entry| entry.path())
        .collect();
    kept.sort();
    kept
}

enum Read<T> {
    Missing,
    Good(T),
    Damaged(String),
    Blocked(String),
}

fn read<T>(path: &Path, parse: Parse<T>) -> Read<T> {
    match std::fs::read(path) {
        Ok(bytes) => parse(&bytes).map_or_else(Read::Damaged, Read::Good),
        Err(e) if e.kind() == ErrorKind::NotFound => Read::Missing,
        Err(e) => Read::Blocked(format!(
            "{} cannot be read, and is not written over: {e}",
            path.display()
        )),
    }
}

/// Read under the lock, and put a damaged file aside.
fn settle<T>(path: &Path, parse: Parse<T>) -> Held<T> {
    match read(path, parse) {
        Read::Missing => Held::Missing,
        Read::Good(value) => Held::Good(value),
        Read::Blocked(why) => Held::Blocked(why),
        Read::Damaged(why) => match put_aside(path, crate::civil_time::unix_seconds()) {
            Ok(kept) => {
                eprintln!(
                    "divoomd: {} was damaged ({why}); it is kept as {}, and a new one is started",
                    path.display(),
                    kept.display()
                );
                Held::PutAside(kept)
            }
            Err(e) => Held::Blocked(format!(
                "{} is damaged ({why}) and cannot be put aside, so it is not written over: {e}",
                path.display()
            )),
        },
    }
}

/// Rename `path` to its dated name, or the first free one after it.
fn put_aside(path: &Path, now: u64) -> std::io::Result<PathBuf> {
    // The bytes may hold a token, whatever mode the file had.
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600))?;
    let stem = path.file_stem().unwrap_or_default().to_string_lossy();
    let time = crate::civil_time::iso_timestamp(now).replace(['-', ':'], "");
    let mut kept = path.with_file_name(format!("{stem}.damaged-{time}.json"));
    let mut n = 1;
    // `symlink_metadata`: a dangling link is a taken name too.
    while kept.symlink_metadata().is_ok() {
        n += 1;
        kept = path.with_file_name(format!("{stem}.damaged-{time}-{n}.json"));
    }
    std::fs::rename(path, &kept)?;
    Ok(kept)
}

/// The folder's lock, held until the file is dropped.
///
/// Two changes at once wait here for milliseconds; see [`PATIENCE`].
fn lock(path: &Path, patience: Duration) -> Result<File, String> {
    let dir = path
        .parent()
        .ok_or_else(|| format!("{} names no directory", path.display()))?;
    let name = dir.join(LOCK_NAME);
    let why = |e: std::io::Error| format!("{} cannot be locked: {e}", name.display());
    std::fs::create_dir_all(dir).map_err(why)?;
    let file = OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .mode(0o600)
        .open(&name)
        .map_err(why)?;
    let give_up = Instant::now() + patience;
    loop {
        match file.try_lock() {
            Ok(()) => return Ok(file),
            Err(TryLockError::WouldBlock) if Instant::now() < give_up => {
                std::thread::sleep(Duration::from_millis(5));
            }
            Err(e) => {
                return Err(format!(
                    "{} cannot be locked, another program may hold it: {e}",
                    name.display()
                ));
            }
        }
    }
}

/// Log why a file is left alone, once: a page asks for the layout every few
/// seconds. Said again when the reason changes or the file was good between.
fn say<T>(path: &Path, held: &Held<T>) {
    static SAID: Mutex<Option<HashMap<PathBuf, String>>> = Mutex::new(None);
    let mut said = SAID.lock().unwrap_or_else(PoisonError::into_inner);
    let said = said.get_or_insert_with(HashMap::new);
    if let Held::Blocked(why) = held {
        if said.insert(path.to_path_buf(), why.clone()).as_ref() != Some(why) {
            eprintln!("divoomd: {why}");
        }
    } else {
        said.remove(path);
    }
}

#[cfg(test)]
#[path = "store_file_tests.rs"]
pub(crate) mod tests;
