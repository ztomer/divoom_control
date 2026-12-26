//! What the files older than the panel record say about panels, taken over
//! once per file. The files stay as they are, and stay the home of their other
//! facts.

use serde_json::Value;
use std::collections::{BTreeMap, HashMap};
use std::path::Path;

use crate::links::Location;
use crate::panels::{is_mock, name_in};
use crate::panels_admitted::Admitted;
use crate::panels_record::{key, Address, Record};
use crate::store_file::{self, Held};

/// The address the page's practice scan (`DIVOOM_MOCK_BLE`) writes into the
/// list of found panels.
const PRACTICE_ADDRESS: &str = "AA:BB:CC:DD:EE:FF";

/// What the page wrote about a panel a scan found.
#[derive(Debug, Default)]
pub(crate) struct Sighting {
    pub(crate) name: String,
    pub(crate) first_seen: Option<String>,
    pub(crate) last_seen: Option<String>,
}

/// A panel an older file knows.
#[derive(Debug)]
pub(crate) struct Row {
    pub(crate) address: String,
    pub(crate) mock: bool,
    /// What it was linked by.
    pub(crate) name: Option<String>,
}

/// What the older files say about panels.
#[derive(Debug, Default)]
pub struct Old {
    /// The panels each file knows, under the key it is taken over by.
    pub(crate) panels: Vec<(&'static str, Vec<Row>)>,
    /// The scans' finds, by address.
    pub(crate) found: BTreeMap<String, Sighting>,
    /// A file could not be read, or was damaged once: a panel that is not
    /// here may still have been heard.
    pub(crate) has_gaps: bool,
}

/// The app's record of what its scans found: a list of objects.
pub(crate) fn parse_found(bytes: &[u8]) -> Result<Vec<Value>, String> {
    match store_file::json(bytes)? {
        Value::Array(rows) if rows.iter().all(Value::is_object) => Ok(rows),
        _ => Err("not a list of found panels".to_string()),
    }
}

impl Old {
    /// Read `links.json`, `topology.json` and the page's list of found panels
    /// from where this daemon has them.
    #[must_use]
    pub fn load() -> Self {
        let mut old = Self::heard();
        old.panels
            .push(("topology.json:panels", old.placed(&crate::wall::layout())));
        old
    }

    /// What of it only a real panel's answer writes: the links and the finds.
    #[must_use]
    pub fn heard() -> Self {
        let found = crate::cloud::config_dir().map(|d| d.join("discovered_devices.json"));
        let links = crate::links::resolve_location();
        Self::from_files(found.as_deref(), links.as_ref())
    }

    pub(crate) fn from_files(found: Option<&Path>, links: Option<&Location>) -> Self {
        let mut old = Self::default();
        if let Some(path) = found {
            let list = store_file::load(path, parse_found);
            old.has_gaps |= matches!(list, Held::Blocked(_)) || store_file::was_damaged(path);
            let rows = list.good().unwrap_or_default();
            old.found = rows.iter().filter_map(found_row).collect();
        }
        let mut linked = Vec::new();
        if let Some(Location { path, named }) = links {
            let list = crate::links::load_from(path);
            old.has_gaps |= matches!(list, Held::Blocked(_)) || store_file::was_damaged(path);
            let all = list.good().unwrap_or_default().links.into_iter();
            let rows = all.map(|l| Row {
                mock: is_mock(&l.args),
                name: name_in(&l.args),
                address: l.id,
            });
            linked.extend(rows.filter(|row| *named || !row.mock));
        }
        old.panels.push(("links.json:panels", linked));
        old
    }

    /// The panels `layout` places. It may hold an address nobody ever heard
    /// (`panels_admitted`), and what is in the record is let in everywhere:
    /// so none is taken while that cannot be told.
    pub(crate) fn placed(&self, layout: &Value) -> Vec<Row> {
        if self.has_gaps {
            return Vec::new();
        }
        let admitted = Admitted::by(self);
        let places = layout["devices"].as_object().into_iter().flatten();
        let places = places.filter(|(address, _)| admitted.admits(address));
        let rows = places.map(|(address, _)| Row {
            address: address.clone(),
            mock: false,
            name: None,
        });
        rows.collect()
    }
}

impl Old {
    /// Every name an older file has, by address: also of a panel that came
    /// into the file after it was taken over.
    pub(crate) fn names(&self) -> HashMap<String, String> {
        let rows = self.panels.iter().flat_map(|(_, rows)| rows);
        let linked = rows.filter_map(|row| Some((key(&row.address), row.name.clone()?)));
        let found = self.found.iter().map(|(a, s)| (key(a), s.name.clone()));
        let all = linked.chain(found);
        all.filter(|(_, name)| !name.is_empty()).collect()
    }
}

fn found_row(row: &Value) -> Option<(String, Sighting)> {
    let time = |field: &str| {
        let seconds = row[field].as_f64()?;
        let since = std::time::Duration::try_from_secs_f64(seconds).ok()?;
        Some(crate::civil_time::iso_timestamp(since.as_secs()))
    };
    let text = row["address"].as_str()?.to_string();
    let sighting = Sighting {
        name: row["name"].as_str().unwrap_or_default().to_string(),
        first_seen: time("first_seen"),
        last_seen: time("last_seen"),
    };
    (key(&text) != key(PRACTICE_ADDRESS)).then_some((text, sighting))
}

impl Record {
    /// Take the panels over from the older files, each file once.
    pub(crate) fn import(&mut self, old: &Old, now: &str) {
        for (source, rows) in &old.panels {
            // Nothing in it yet: the file may be filled later.
            if rows.is_empty() || self.imported.contains_key(*source) {
                continue;
            }
            for Row {
                address: text,
                mock,
                name,
            } in rows
            {
                if key(text) == key(PRACTICE_ADDRESS) {
                    continue;
                }
                let Some(address) = Address::of_link(text, *mock) else {
                    eprintln!("divoomd: {source}: {text:?} is no panel's address; it is left out");
                    continue;
                };
                if let Some(at) = self.panel_for(address, None) {
                    self.hear(at, name.as_deref().unwrap_or_default());
                }
            }
            self.imported.insert((*source).to_string(), now.to_string());
        }
        for (text, sighting) in &old.found {
            let known = self.panels.iter().position(|p| p.is_at(text));
            let Some(at) = known.filter(|at| !self.panels[*at].is_practice()) else {
                continue;
            };
            let is_news = self.panels[at].last_seen <= sighting.last_seen;
            if is_news || self.panels[at].heard_name.is_none() {
                self.hear(at, &sighting.name);
            }
            let panel = &mut self.panels[at];
            if is_news {
                panel.last_seen.clone_from(&sighting.last_seen);
            }
            if panel.first_seen.is_none() {
                panel.first_seen.clone_from(&sighting.first_seen);
            }
        }
    }
}
