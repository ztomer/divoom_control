//! One record per panel (DV.PANELREGISTRY).
//!
//! What a panel IS used to be read from its live link: a panel that was off
//! had no model, no size and the generic shape, and a wall was laid out from
//! that. Here a panel is a record of its own, with an id this file makes. A
//! link, a scan and a place are things that happen to it.
//!
//! WHAT MAKES A PANEL: a link that succeeded, or the import of what the older
//! files say (`Old`). A scan makes none, because what it hears may be the
//! neighbour's: its names are held in memory, and a panel already known takes
//! its name and time from them.
//!
//! THE MODEL is a fact of the hardware. The first name that matches one sets
//! it and a later name never clears it. Size, shape and features are not
//! stored: they follow from the model (`panel_model`).
//!
//! ONE WRITER: [`Panels::change`]. It changes a copy, checks the rules, writes
//! the file (`panels_store`) and only then shows the copy to readers, so a
//! write that fails changes nothing.
//!
//! A mock is a practice panel. The record knows it while the daemon runs, and
//! writes it only to a file the operator NAMED: the rule of `links.rs`.

use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::sync::{Mutex, PoisonError, RwLock};

use crate::daemon::Daemon;
use crate::links::{Location, Wanted};
use crate::panel_model;
use crate::panels_admitted::Admitted;
use crate::panels_import::Old;
use crate::panels_record::{key, Address, By, Id, Record};
use crate::panels_store::Store;

pub(crate) fn is_mock(args: &Value) -> bool {
    args["mock"].as_bool() == Some(true)
}

/// The name a connect request gives its panel.
pub(crate) fn name_in(args: &Value) -> Option<String> {
    let name = args["device_name"].as_str().or(args["name"].as_str())?;
    Some(name.to_string())
}

/// What an answer says about the panel at an address.
pub struct Facts {
    /// `None` when only a scan heard it, or nothing did.
    pub id: Option<Id>,
    /// Empty when nobody has named it.
    pub name: String,
    pub what: panel_model::Panel,
}

impl Facts {
    /// The fields every entry carries beside the address.
    #[must_use]
    pub fn fields(&self) -> Value {
        let mut all = json!({"panel": self.id, "name": self.name});
        crate::daemon_status::merge(&mut all, &self.what.fields());
        all
    }
}

/// The daemon's record of its panels.
#[derive(Default)]
pub struct Panels {
    record: RwLock<Record>,
    /// The names of what a scan or a link heard, by address: also of a panel
    /// that is not the owner's, and of one that could not be written down.
    heard: Mutex<HashMap<String, String>>,
    /// The addresses a real panel answered to while this daemon ran.
    answered: Mutex<HashSet<String>>,
    /// Reads what the older files heard, for a daemon that has such files.
    older: Option<fn() -> Old>,
    /// `None` = this daemon keeps its record in memory. Held for a whole
    /// change, so there is one at a time.
    store: Mutex<Option<Store>>,
}

impl Panels {
    /// A record kept in the file at `location`, with what `old` says that it
    /// has not taken over yet.
    #[must_use]
    pub fn at(location: Location, old: &Old) -> Self {
        let (store, record) = Store::open(location);
        let panels = Self {
            record: RwLock::new(record),
            heard: Mutex::new(old.names()),
            answered: Mutex::default(),
            older: None,
            store: Mutex::new(Some(store)),
        };
        let now = now();
        let before = panels.snapshot().imported.len();
        panels.change_or_say("import", |r| r.import(old, &now));
        let record = panels.snapshot();
        if record.imported.len() > before {
            let all = record.panels.len();
            let known = record.panels.iter().filter(|p| p.model.is_some()).count();
            eprintln!(
                "divoomd: panels taken over from the older files: {all}, {known} with a model"
            );
        }
        panels
    }

    /// The one way the record changes. `why` is for the reason of a refusal.
    ///
    /// # Errors
    ///
    /// When a rule is broken, another program keeps the file, the file is not
    /// to be written over, or the write fails. The record is then as it was.
    pub fn change(&self, why: &str, edit: impl FnOnce(&mut Record)) -> Result<(), String> {
        let mut store = self.store.lock().unwrap_or_else(PoisonError::into_inner);
        let now = self.snapshot();
        let next = match store.as_mut() {
            Some(store) => store.change(&now, edit),
            None => now.edited(edit),
        }
        .map_err(|e| format!("the panels are not changed ({why}): {e}"))?;
        *self.record.write().unwrap_or_else(PoisonError::into_inner) = next;
        drop(store);
        Ok(())
    }

    fn change_or_say(&self, why: &str, edit: impl FnOnce(&mut Record)) {
        if let Err(e) = self.change(why, edit) {
            eprintln!("divoomd: {e}");
        }
    }

    /// The record as it is now.
    #[must_use]
    pub fn snapshot(&self) -> Record {
        let record = self.record.read().unwrap_or_else(PoisonError::into_inner);
        record.clone()
    }

    fn heard(&self) -> std::sync::MutexGuard<'_, HashMap<String, String>> {
        self.heard.lock().unwrap_or_else(PoisonError::into_inner)
    }

    fn answered(&self) -> std::sync::MutexGuard<'_, HashSet<String>> {
        self.answered.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// The addresses that may key what the owner has stored. It reads files:
    /// ask before a store's lock is taken.
    #[must_use]
    pub fn admitted(&self) -> Admitted {
        let old = self.older.map_or_else(Old::default, |read| read());
        let mut all = Admitted::by(&old).and_known(&self.snapshot());
        all.addresses.extend(self.answered().iter().cloned());
        let store = self.store.lock().unwrap_or_else(PoisonError::into_inner);
        all.has_gaps |= store.as_ref().is_some_and(Store::has_gaps);
        drop(store);
        all
    }

    /// A link to `text` succeeded, by the connect request `args`; `name` is
    /// what the panel calls itself.
    pub fn linked(&self, text: &str, args: &Value, name: Option<String>) {
        let mut told = [name, name_in(args)].into_iter().flatten();
        if let Some(name) = told.find(|name| !name.is_empty()) {
            self.heard().insert(key(text), name);
        }
        let name = self.heard().get(&key(text)).cloned().unwrap_or_default();
        if !is_mock(args) {
            self.answered().insert(key(text));
        }
        let Some(address) = Address::of_link(text, is_mock(args)) else {
            return;
        };
        let now = now();
        self.change_or_say("a link", |r| {
            if let Some(at) = r.panel_for(address, Some(now.clone())) {
                r.hear(at, &name);
                r.panels[at].last_seen = Some(now);
            }
        });
    }

    /// A scan found these: objects with an `address` and a `name`.
    pub fn scanned(&self, found: &[Value]) {
        let all = found.iter().filter_map(|d| d["address"].as_str());
        self.answered().extend(all.map(key));
        let rows: Vec<(&str, &str)> = found
            .iter()
            .filter_map(|d| Some((d["address"].as_str()?, d["name"].as_str()?)))
            .collect();
        self.heard()
            .extend(rows.iter().map(|(a, n)| (key(a), (*n).to_string())));
        let now = now();
        self.change_or_say("a scan", |r| {
            for (text, name) in rows {
                if let Some(at) = r.panels.iter().position(|p| p.is_at(text)) {
                    r.hear(at, name);
                    r.panels[at].last_seen = Some(now.clone());
                }
            }
        });
    }

    /// What is known about the panel at `text`, linked or not. `live` is the
    /// name its link has for it now: one written into the panel since it was
    /// last heard is newer than the record.
    #[must_use]
    pub fn facts(&self, text: &str, live: Option<&str>) -> Facts {
        let live = live.filter(|name| !name.is_empty());
        let heard = self.heard().get(&key(text)).cloned();
        let record = self.record.read().unwrap_or_else(PoisonError::into_inner);
        let Some(panel) = record.at(text) else {
            let name = live.map(str::to_string).or(heard);
            return Facts {
                id: None,
                what: panel_model::from_name(name.as_deref()),
                name: name.unwrap_or_default(),
            };
        };
        let is_newer = panel.name_by == By::Heard && panel.heard_name.as_deref() != live;
        Facts {
            id: Some(panel.id.clone()),
            name: live.filter(|_| is_newer).unwrap_or(&panel.name).to_string(),
            what: panel.what(live),
        }
    }

    /// For `get_status`: the damaged files that are kept, and why a change is
    /// refused when it is.
    #[must_use]
    pub fn status(&self) -> Value {
        let store = self.store.lock().unwrap_or_else(PoisonError::into_inner);
        store.as_ref().map_or_else(
            || json!({"damaged_files": [], "refused": null}),
            Store::status,
        )
    }
}

fn now() -> String {
    crate::civil_time::iso_timestamp(crate::civil_time::unix_seconds())
}

impl Daemon {
    /// Keep the panels and the links where this home, or the operator, has
    /// them. Only the PROCESS asks for this: a `Daemon` a test builds writes
    /// no file, so no test can write the owner's or erase it.
    pub fn persist_at_home(&mut self) {
        self.persist(
            crate::panels_store::resolve_location(),
            crate::links::resolve_location(),
        );
    }

    /// Keep the panels in one file and what is linked in another; without a
    /// place, in memory. Both at once, because the record says which of the
    /// wall's slots are panels.
    pub fn persist(&mut self, panels: Option<Location>, links: Option<Location>) {
        if let Some(location) = panels {
            self.panels = Panels::at(location, &Old::load());
            self.panels.older = Some(Old::heard);
        }
        self.links = links.map_or_else(Wanted::none, |l| Wanted::at(l, &self.panels));
    }
}

#[cfg(test)]
#[path = "panels_tests.rs"]
mod tests;
