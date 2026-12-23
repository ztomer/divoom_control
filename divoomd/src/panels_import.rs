//! What the files older than the panel record say about panels, taken over
//! once per file. The files stay as they are, and stay the home of their other
//! facts.

use serde_json::Value;
use std::collections::{BTreeMap, HashMap};

use crate::panels::{is_mock, name_in};
use crate::panels_record::{key, Address, Record};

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
}

impl Old {
    /// Read `links.json`, `topology.json` and the page's list of found panels
    /// from where this daemon has them.
    #[must_use]
    pub fn load() -> Self {
        let links = crate::links::resolve_location()
            .and_then(|l| Some((crate::links::load_from(&l.path).good()?, l.named)))
            .map_or_else(Vec::new, |(state, named)| {
                let all = state.links.into_iter();
                let rows = all.map(|l| Row {
                    mock: is_mock(&l.args),
                    name: name_in(&l.args),
                    address: l.id,
                });
                rows.filter(|row| named || !row.mock).collect()
            });
        let layout = crate::wall::load_topology();
        let placed = layout["devices"].as_object().into_iter().flatten();
        let placed = placed.map(|(address, _)| Row {
            address: address.clone(),
            mock: false,
            name: None,
        });
        Self {
            panels: vec![
                ("links.json:panels", links),
                ("topology.json:panels", placed.collect()),
            ],
            found: crate::reported_panels::found()
                .iter()
                .filter_map(found_row)
                .collect(),
        }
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
