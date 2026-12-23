//! What this daemon holds, remembered across a restart (P2.7's remainder).
//!
//! Traced on 2026-10-18 (Pixoo-1, v0.41.2): with the GUI running, three
//! SIGTERMs of the daemon each had the GUI respawn a new one and nothing
//! else — no `connect` for 60 s, `device_status` `devices: []`, and the panel
//! stayed dark until the user clicked it. The cause was that a daemon starts
//! with an empty fleet and the only thing that knew which panels to link was
//! a CLIENT: the GUI, which remembered its own panels and asked for them
//! back (`divoom_gui/panel_relink.py`).
//!
//! That fixes the GUI's panels and nothing else. A panel a CLI or an MCP
//! client linked had no client left holding the memory, and a wall's slots
//! were never a link at all (`MatrixWall` connect links nothing itself), so
//! both stayed dark after a restart until a human clicked.
//!
//! So the daemon remembers what it holds. Every link it adopts is written
//! down — the id and the connect request that made it — and every link the
//! user drops is forgotten. On startup the daemon replays that list, one
//! panel at a time (BLE refuses a second concurrent connect), and then
//! restores the wall. The GUI's own relink stays: it is the client's path,
//! it works when this file was lost, and the two agree because the daemon
//! skips a panel it already holds.
//!
//! WHERE THE LIST LIVES. `~/.config/divoom-control/links.json`, or the file
//! `DIVOOM_LINKS_PATH` names. It is a plain record of what was connected —
//! not a cache of anything derivable, and private, because a Wi-Fi link's
//! arguments hold the panel's token — and it is written
//! whole (`private_file`), so a crash mid-write cannot leave half a list. One
//! that is damaged all the same is put aside, not written over
//! (`store_file`).
//!
//! WHO WRITES IT. Only a daemon that was given a path writes one: the
//! PROCESS (`main.rs`) decides, a `Daemon` value built by a test does not.
//! Without that rule every test that connects a panel would write the
//! developer's real list, and a test that disconnects everything would
//! ERASE it.
//!
//! A MOCK panel is a test double, not a panel: the daemon's default list
//! belongs to the user's panels, and a mock written into it would send every
//! later start looking for a device called `MOCK_MAC` on the radio. So a
//! mock is written down only when the list was NAMED (`DIVOOM_LINKS_PATH`) —
//! which is exactly what a test does when it wants a mock remembered.

use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};
use std::path::PathBuf;

use crate::daemon::Daemon;
use crate::protocol::{make_request, ArgNames};
use crate::store_file::{self, Held};

/// How long the daemon waits before it starts restoring, so the client that
/// started it gets the radio first.
///
/// The GUI connects its saved panel the moment the daemon answers, and BLE
/// allows one connect at a time: a restore that grabbed the radio first
/// would answer the GUI's connect with `busy`, and the GUI's startup connect
/// would fail. The restore is the BACKSTOP (it covers the CLI, the MCP
/// server and the wall, which have no client-side memory), so it waits.
const RESTORE_DELAY: std::time::Duration = std::time::Duration::from_secs(2);

/// One panel this daemon holds, and the connect request that made it.
#[derive(Clone, Serialize, Deserialize)]
pub struct WantedLink {
    /// The id the fleet knows it by: a mac, or `LAN:<ip>`.
    pub id: String,
    /// The `connect` arguments that produced the link, replayed verbatim.
    pub args: Value,
}

/// By hand: a Wi-Fi link's arguments hold the panel's token.
impl std::fmt::Debug for WantedLink {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("WantedLink")
            .field("id", &self.id)
            .field("args", &ArgNames(&self.args))
            .finish()
    }
}

/// The wall this daemon holds: its slots and the cell size they were laid
/// out with.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct WantedWall {
    pub slots: Map<String, Value>,
    pub cell_size: i64,
}

/// The saved list, as it is on disk.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct State {
    #[serde(default)]
    pub links: Vec<WantedLink>,
    #[serde(default)]
    pub wall: Option<WantedWall>,
}

/// Where the list lives, and whether that path was NAMED by the operator
/// (`DIVOOM_LINKS_PATH`) rather than derived from the config directory.
#[derive(Clone, Debug)]
pub struct Location {
    pub path: PathBuf,
    /// Named, not derived: a mock panel may be written into a named list.
    pub named: bool,
}

/// The list's location: the file the operator named, or the one in the
/// config directory.
#[must_use]
pub fn resolve_location() -> Option<Location> {
    if let Ok(p) = std::env::var("DIVOOM_LINKS_PATH") {
        if !p.is_empty() {
            return Some(Location {
                path: PathBuf::from(p),
                named: true,
            });
        }
    }
    let mut dir = crate::cloud::config_dir()?;
    dir.push("links.json");
    Some(Location {
        path: dir,
        named: false,
    })
}

/// The list's shape, for `store_file`.
fn parse(bytes: &[u8]) -> Result<State, String> {
    let list = store_file::json(bytes)?;
    if !list.is_object() {
        return Err("not a list of links: an object is expected".to_string());
    }
    // Not serde's own words: they quote the value, and it can be a token.
    serde_json::from_value(list).map_err(|_| "not a list of links".to_string())
}

/// Read the saved list from `path`: a damaged one is put aside
/// (`store_file`), and must not keep the daemon from starting.
#[must_use]
pub fn load_from(path: &std::path::Path) -> Held<State> {
    store_file::load(path, parse)
}

/// Drop the wall slots `reported` does not admit (a wall left with none is
/// no wall); the dropped slot ids.
pub fn drop_unreported_slots(
    state: &mut State,
    reported: &crate::reported_panels::Reported,
) -> Vec<String> {
    let Some(wall) = state.wall.as_mut() else {
        return Vec::new();
    };
    let dropped = reported.retain_admitted(&mut wall.slots);
    if wall.slots.is_empty() {
        state.wall = None;
    }
    dropped
}

/// One change to the list.
#[derive(Clone)]
enum Edit {
    Link(WantedLink),
    Forget(String),
    ForgetAll,
    Wall(Option<WantedWall>),
}

impl Edit {
    fn apply(&self, state: &mut State) {
        match self {
            Self::Link(link) => {
                let known = state
                    .links
                    .iter_mut()
                    .find(|l| l.id.eq_ignore_ascii_case(&link.id));
                match known {
                    Some(known) => known.args.clone_from(&link.args),
                    None => state.links.push(link.clone()),
                }
            }
            Self::Forget(id) => state.links.retain(|l| !l.id.eq_ignore_ascii_case(id)),
            Self::ForgetAll => state.links.clear(),
            Self::Wall(wall) => state.wall.clone_from(wall),
        }
    }

    /// Whether `later` leaves nothing of this change.
    fn is_undone_by(&self, later: &Self) -> bool {
        let id = |edit: &Self| match edit {
            Self::Link(link) => Some(link.id.to_ascii_lowercase()),
            Self::Forget(id) => Some(id.to_ascii_lowercase()),
            Self::ForgetAll | Self::Wall(_) => None,
        };
        match (self, later) {
            (Self::Wall(_), Self::Wall(_)) => true,
            (Self::Wall(_), _) | (_, Self::Wall(_)) => false,
            (_, Self::ForgetAll) => true,
            (one, later) => id(one).is_some() && id(one) == id(later),
        }
    }
}

/// The list as this daemon knows it, and its changes that are not on the disk
/// yet: a save that failed is made again with the next one.
#[derive(Default)]
struct Known {
    state: State,
    unsaved: Vec<Edit>,
}

/// The daemon's saved list. The page writes the file too, when it restores a
/// backup, so a change is made to what the file holds then and not to a copy.
pub struct Wanted {
    inner: tokio::sync::Mutex<Known>,
    /// Where the list is written. `None` = this daemon keeps no list.
    path: Option<PathBuf>,
    /// The path was named by the operator, so a mock may be written into it.
    named: bool,
}

impl Default for Wanted {
    fn default() -> Self {
        Self::none()
    }
}

impl Wanted {
    /// A daemon that keeps no list: nothing is written, nothing is restored.
    #[must_use]
    pub fn none() -> Self {
        Self {
            inner: tokio::sync::Mutex::new(Known::default()),
            path: None,
            named: false,
        }
    }

    /// A daemon that keeps its list in `path`, reading what is already there.
    #[must_use]
    pub fn at(location: Location) -> Self {
        let mut state = load_from(&location.path).good().unwrap_or_default();
        if !location.named {
            // D.DV2: a wall slot no real device ever reported is dropped on
            // the way in and the list rewritten without it -- the owner's
            // list carried two test macs as slots, and every start replayed a
            // wall over them.
            let reported = crate::reported_panels::Reported::load();
            let dropped = drop_unreported_slots(&mut state, &reported);
            if !dropped.is_empty() {
                eprintln!(
                    "divoomd: links.json held wall slots no device ever reported; dropped: {}",
                    dropped.join(", ")
                );
                let without = store_file::change(&location.path, parse, |now| {
                    now.map(|mut now| {
                        drop_unreported_slots(&mut now, &reported);
                        now
                    })
                });
                if let Err(e) = without {
                    eprintln!("divoomd: cannot save the linked panels: {e}");
                }
            }
        }
        Self {
            inner: tokio::sync::Mutex::new(Known {
                state,
                unsaved: Vec::new(),
            }),
            path: Some(location.path),
            named: location.named,
        }
    }

    /// Is this link written down?
    ///
    /// A mock panel is a test double: it belongs in a list that was NAMED,
    /// never in the user's default one.
    fn is_written_down(&self, args: &Value) -> bool {
        let is_mock = args.get("mock").and_then(Value::as_bool).unwrap_or(false);
        !is_mock || self.named
    }

    /// Make one change, and write it down if this daemon keeps a list.
    async fn change(&self, edit: Edit) {
        let mut known = self.inner.lock().await;
        edit.apply(&mut known.state);
        let Some(path) = self.path.as_ref() else {
            return;
        };
        known.unsaved.retain(|earlier| !earlier.is_undone_by(&edit));
        known.unsaved.push(edit);
        let saved = store_file::change(path, parse, |now| {
            Some(match now {
                Some(mut now) => {
                    known.unsaved.iter().for_each(|e| e.apply(&mut now));
                    now
                }
                None => known.state.clone(),
            })
        });
        match saved {
            Ok(saved) => {
                known.unsaved.clear();
                known.state = saved.unwrap_or_default();
            }
            Err(e) => eprintln!("divoomd: cannot save the linked panels: {e}"),
        }
    }

    /// Remember a link the daemon just took.
    pub async fn remember_link(&self, id: &str, args: Value) {
        if self.is_written_down(&args) {
            let id = id.to_string();
            self.change(Edit::Link(WantedLink { id, args })).await;
        }
    }

    /// Forget one link: the user dropped that panel.
    pub async fn forget_link(&self, id: &str) {
        self.change(Edit::Forget(id.to_string())).await;
    }

    /// Forget every link: the user dropped them all.
    pub async fn forget_all_links(&self) {
        self.change(Edit::ForgetAll).await;
    }

    /// Remember the wall's slots -- in the owner's default list, only the
    /// slots a real device has reported (D.DV2).
    pub async fn remember_wall(&self, mut slots: Map<String, Value>, cell_size: i64) {
        if self.path.is_some() && !self.named {
            crate::reported_panels::Reported::load().retain_admitted(&mut slots);
        }
        let wall = (!slots.is_empty()).then_some(WantedWall { slots, cell_size });
        self.change(Edit::Wall(wall)).await;
    }

    /// Forget the wall: it was torn down.
    pub async fn forget_wall(&self) {
        self.change(Edit::Wall(None)).await;
    }

    /// Whether a link to `id` is written down: the user (or a client) linked
    /// it, so it is wanted linked whoever else borrows it.
    pub async fn remembers(&self, id: &str) -> bool {
        self.inner
            .lock()
            .await
            .state
            .links
            .iter()
            .any(|l| l.id.eq_ignore_ascii_case(id))
    }

    /// The saved list, as it is right now.
    pub async fn snapshot(&self) -> State {
        self.inner.lock().await.state.clone()
    }
}

impl Daemon {
    /// Keep the linked panels in `location`, so they come back after a
    /// restart (P2.7's remainder).
    ///
    /// Only the PROCESS asks for this. A `Daemon` built by a test keeps no
    /// list, so a test that connects a panel cannot write the developer's
    /// real one — and a test that disconnects everything cannot erase it.
    pub fn persist_links(&mut self, location: Location) {
        self.links = Wanted::at(location);
    }
}

/// Bring back what this daemon held before it restarted.
///
/// The order is the wall LAST: a wall reuses the transports of the panels it
/// shares with the fleet, so the panels have to be linked first.
pub async fn restore(daemon: &Daemon) {
    let saved = daemon.links.snapshot().await;
    if saved.links.is_empty() && saved.wall.is_none() {
        return;
    }
    tokio::time::sleep(RESTORE_DELAY).await;
    for link in &saved.links {
        // `connect` waits while a client holds the radio and answers a panel
        // that client already linked from the fleet (D.DV2c), so the restore
        // needs no retry loop of its own.
        let req = make_request("connect", Some(link.args.clone()), None);
        let reply = crate::daemon_connect::cmd_connect(daemon, &req).await;
        let ok = reply
            .get("success")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        eprintln!(
            "divoomd: restoring {}: {}",
            link.id,
            if ok { "linked" } else { "failed" }
        );
    }
    if let Some(wall) = saved.wall {
        let args = json!({"slots": wall.slots, "cell_size": wall.cell_size});
        let req = make_request("wall_configure", Some(args), None);
        let reply = crate::wall::cmd_wall_configure(daemon, &req).await;
        let ok = reply
            .get("success")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        eprintln!(
            "divoomd: restoring the wall: {}",
            if ok { "configured" } else { "failed" }
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_lists_the_app_calls_whole() {
        store_file::tests::the_shared_shapes("links.json", parse);
    }

    /// While the file is blocked every change waits, so what a later one
    /// leaves nothing of is not kept.
    #[test]
    fn a_change_undone_by_a_later_one_is_not_kept() {
        let link = |id: &str| {
            Edit::Link(WantedLink {
                id: id.to_string(),
                args: json!({}),
            })
        };
        let forget = |id: &str| Edit::Forget(id.to_string());
        assert!(link("a").is_undone_by(&link("A")));
        assert!(link("a").is_undone_by(&forget("a")));
        assert!(forget("a").is_undone_by(&link("a")));
        assert!(forget("a").is_undone_by(&Edit::ForgetAll));
        assert!(Edit::ForgetAll.is_undone_by(&Edit::ForgetAll));
        assert!(Edit::Wall(None).is_undone_by(&Edit::Wall(None)));
        assert!(!link("a").is_undone_by(&link("b")));
        assert!(!Edit::ForgetAll.is_undone_by(&link("a")));
        assert!(!Edit::Wall(None).is_undone_by(&Edit::ForgetAll));
        assert!(!link("a").is_undone_by(&Edit::Wall(None)));
    }
}
