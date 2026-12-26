//! Which addresses may key what the owner has stored (D.DV2).
//!
//! Found 2026-10-31 in the owner's own state: four placements
//! `11:22:33:44:55:01`..`04` from an old invented fleet in `topology.json`,
//! and two test macs `AA:00:00:00:00:01`/`BB:00:00:00:00:02` as wall slots in
//! `links.json`. No radio ever answered to any of them, yet they were listed
//! as offline panels, and every daemon start replayed a wall over them.
//!
//! The class: stored state keyed by an address that was WRITTEN, never HEARD.
//! So an address is let in when the panel record knows it, or a real panel
//! answered to it: a scan, or a link that was no practice one. The files that
//! say so (`panels_import`) are read again at each question, because a
//! restored backup writes them while the daemon runs. A `LAN:<ip>` is let in
//! when it is an IP: the owner typed it, and it is no mac anyone could invent.
//!
//! Every writer of such state asks here (`topology.json`'s placements,
//! `links.json`'s wall slots, the hot-channel verdicts), and so does every
//! LOAD, which is how the invented entries on the disk go. A store the
//! operator NAMED (an env var) is a test's, and a test double belongs there.

use serde_json::{Map, Value};
use std::collections::HashSet;

use crate::panel_id::PanelId;
use crate::panels_import::Old;
use crate::panels_record::{key, Panel, Record};

/// The addresses that are let in, as they were when it was asked for.
#[derive(Clone, Debug, Default)]
pub struct Admitted {
    /// As [`key`] spells them.
    pub(crate) addresses: HashSet<String>,
    /// Something that says so could not be read, or was damaged once.
    pub(crate) has_gaps: bool,
}

impl Admitted {
    /// Those the older files heard.
    pub(crate) fn by(old: &Old) -> Self {
        let rows = old.panels.iter().flat_map(|(_, rows)| rows);
        let linked = rows.filter(|row| !row.mock).map(|row| &row.address);
        Self {
            addresses: linked.chain(old.found.keys()).map(|a| key(a)).collect(),
            has_gaps: old.has_gaps,
        }
    }

    /// Those of `record` too, without its practice panels.
    pub(crate) fn and_known(mut self, record: &Record) -> Self {
        let real = record.panels.iter().filter(|p| !p.is_practice());
        self.addresses.extend(real.flat_map(Panel::keys));
        self
    }

    /// Whether `address` may key what the owner has stored.
    ///
    /// With a gap every real address may: what is kept without cause can be
    /// deleted later, a dropped place or slot cannot come back.
    #[must_use]
    pub fn admits(&self, address: &str) -> bool {
        if address.starts_with("LAN:") || self.has_gaps {
            return PanelId::parse(address).is_some();
        }
        self.addresses.contains(&key(address))
    }

    /// Drop every key of `map` that is not let in; the dropped keys, in the
    /// map's order.
    pub fn retain(&self, map: &mut Map<String, Value>) -> Vec<String> {
        let dropped: Vec<String> = map.keys().filter(|k| !self.admits(k)).cloned().collect();
        for key in &dropped {
            map.remove(key);
        }
        dropped
    }
}

#[cfg(test)]
#[path = "panels_admitted_tests.rs"]
mod tests;
