//! `panels.json`: where the panel record is kept (DV.PANELREGISTRY).
//!
//! Reading, putting a damaged file aside and writing whole are `store_file`'s.
//! What this file adds:
//!
//! - `panels.prev.json`, the file as it was before the last change. It is used
//!   when `panels.json` is damaged.
//! - ONE WRITER: `.panels.lock`, held for as long as the daemon runs. A second
//!   daemon on the same home reads the record and refuses to change it.
//! - A file a NEWER version wrote is left as it is, and changes are refused.
//!
//! A change is made to what the file holds then, so an edit by hand is kept.

use serde::Serialize;
use serde_json::{json, Value};
use std::fs::{File, OpenOptions};
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};

use crate::links::Location;
use crate::panels_record::{Record, VERSION};
use crate::store_file::{self, Held};

const LOCK_NAME: &str = ".panels.lock";

/// The file the operator named (`DIVOOM_PANELS_PATH`), or `panels.json` in the
/// config directory.
#[must_use]
pub fn resolve_location() -> Option<Location> {
    let name = std::env::var("DIVOOM_PANELS_PATH").unwrap_or_default();
    if !name.is_empty() {
        return Some(Location {
            path: PathBuf::from(name),
            named: true,
        });
    }
    Some(Location {
        path: crate::cloud::config_dir()?.join("panels.json"),
        named: false,
    })
}

/// What the file holds.
#[derive(Serialize)]
#[serde(untagged)]
enum Stored {
    Known(Record),
    /// A record of this version, newer than [`VERSION`]. Never written: `skip`
    /// makes that an error.
    #[serde(skip)]
    Newer(u64),
}

fn parse(bytes: &[u8]) -> Result<Stored, String> {
    let all = store_file::json(bytes)?;
    if let Some(newer) = all["version"].as_u64().filter(|v| *v > VERSION) {
        return Ok(Stored::Newer(newer));
    }
    // Not serde's own words: they quote the file.
    let record: Record =
        serde_json::from_value(all).map_err(|_| "not a record of panels".to_string())?;
    record.check()?;
    Ok(Stored::Known(record))
}

/// The record's file, and whether this daemon may write it.
pub struct Store {
    location: Location,
    /// Held for life. `None` = another program has it.
    lock: Option<File>,
    /// Why the last change was refused, or the next one will be.
    refused: Option<String>,
    /// The file is there and its panels are not known.
    is_unread: bool,
}

impl Store {
    /// Open the file at `location`, and what it holds. Without a good one the
    /// record is empty.
    #[must_use]
    pub fn open(location: Location) -> (Self, Record) {
        let mut store = Self {
            location,
            lock: None,
            refused: None,
            is_unread: false,
        };
        let path = store.location.path.clone();
        store.refused = store.hold().err();
        let record = match store_file::load(&path, parse) {
            Held::Good(Stored::Known(record)) => record,
            Held::Good(Stored::Newer(version)) => {
                store.refused = Some(is_newer(&path, version));
                store.is_unread = true;
                Record::default()
            }
            Held::Blocked(why) => {
                store.refused = Some(why);
                store.is_unread = true;
                Record::default()
            }
            Held::PutAside(_) => store.use_previous(),
            Held::Missing => Record::default(),
        };
        if let Some(why) = &store.refused {
            eprintln!("divoomd: the panels can be read and not changed: {why}");
        }
        (store, record)
    }

    fn previous(&self) -> PathBuf {
        self.location.path.with_extension("prev.json")
    }

    /// The copy from before the last change, made the file again.
    fn use_previous(&mut self) -> Record {
        let previous = self.previous();
        let Held::Good(Stored::Known(record)) = store_file::load(&previous, parse) else {
            eprintln!("divoomd: there is no earlier copy of the panels; the list starts empty");
            return Record::default();
        };
        eprintln!("divoomd: the panels are taken from {}", previous.display());
        if self.lock.is_some() {
            let again = store_file::change(&self.location.path, parse, |now| {
                Some(now.unwrap_or_else(|| Stored::Known(record.clone())))
            });
            self.refused = again.err();
        }
        record
    }

    /// Take the lock for life, unless it is held already.
    fn hold(&mut self) -> Result<(), String> {
        if self.lock.is_some() {
            return Ok(());
        }
        let path = &self.location.path;
        let name = path.with_file_name(LOCK_NAME);
        let why = |e: std::io::Error| format!("{} cannot be locked: {e}", name.display());
        std::fs::create_dir_all(path.parent().unwrap_or(path)).map_err(why)?;
        let file = OpenOptions::new()
            .create(true)
            .truncate(false)
            .write(true)
            .mode(0o600)
            .open(&name)
            .map_err(why)?;
        file.try_lock().map_err(|e| {
            let path = path.display();
            format!("another Divoom background service keeps {path} ({e})")
        })?;
        self.lock = Some(file);
        Ok(())
    }

    /// `memory` with `edit` made to it, on the disk when it says so.
    ///
    /// # Errors
    ///
    /// When it is not to be written, or breaks a rule. The file is then as it
    /// was.
    pub fn change(
        &mut self,
        memory: &Record,
        edit: impl FnOnce(&mut Record),
    ) -> Result<Record, String> {
        let changed = self.hold().and_then(|()| self.write(memory, edit));
        self.refused = changed.as_ref().err().cloned();
        changed
    }

    fn write(&self, memory: &Record, edit: impl FnOnce(&mut Record)) -> Result<Record, String> {
        let path = &self.location.path;
        let named = self.location.named;
        let mut outcome = Err("nothing was changed".to_string());
        store_file::change(path, parse, |now| {
            let on_disk = match now {
                Some(Stored::Newer(version)) => {
                    outcome = Err(is_newer(path, version));
                    return None;
                }
                Some(Stored::Known(record)) => Some(record),
                None => None,
            };
            let (next, to_write) = match after(memory, on_disk.clone(), named, edit) {
                Ok(next) => next,
                Err(why) => {
                    outcome = Err(why);
                    return None;
                }
            };
            let to_write = to_write.map(Stored::Known);
            if let (Some(_), Some(before)) = (&to_write, on_disk) {
                if let Err(why) = keep(&self.previous(), &before) {
                    outcome = Err(why);
                    return None;
                }
            }
            outcome = Ok(next);
            to_write
        })?;
        outcome
    }

    /// Whether a panel that is not in the record may have been in the file.
    #[must_use]
    pub fn has_gaps(&self) -> bool {
        self.is_unread || store_file::was_damaged(&self.location.path)
    }

    /// For `get_status`: see [`crate::panels::Panels::status`].
    #[must_use]
    pub fn status(&self) -> Value {
        let mut kept = store_file::damaged_copies(&self.location.path);
        kept.extend(store_file::damaged_copies(&self.previous()));
        json!({"damaged_files": kept, "refused": self.refused})
    }
}

/// The record after `edit`, and what of it the file has to hold when that is
/// not there yet. Practice panels go into a named file only.
fn after(
    memory: &Record,
    on_disk: Option<Record>,
    named: bool,
    edit: impl FnOnce(&mut Record),
) -> Result<(Record, Option<Record>), String> {
    let mut memory = memory.clone();
    let rev = memory.rev;
    let practice = if named {
        Vec::new()
    } else {
        memory.take_practice()
    };
    let before = on_disk.unwrap_or(memory);
    let mut now = before.clone();
    now.rev = now.rev.max(rev);
    now.panels.extend(practice);
    let next = now.edited(edit)?;
    let mut saved = next.clone();
    if !named {
        saved.take_practice();
    }
    let is_same = saved.panels == before.panels && saved.imported == before.imported;
    Ok((next, (!is_same).then_some(saved)))
}

fn keep(path: &Path, record: &Record) -> Result<(), String> {
    let text = serde_json::to_string_pretty(record).map_err(|e| e.to_string())?;
    crate::private_file::write_private(path, &text)
}

fn is_newer(path: &Path, version: u64) -> String {
    format!(
        "{} was written by a newer version of this app (its version is {version}, this one knows \
         {VERSION}); it is left as it is",
        path.display()
    )
}
