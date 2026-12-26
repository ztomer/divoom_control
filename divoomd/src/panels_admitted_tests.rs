use super::*;
use crate::links::Location;
use crate::panels::Panels;
use crate::store_file;
use serde_json::json;
use std::path::{Path, PathBuf};

const FOUND: &str = "f90d2cc9-420e-65f9-9e06-f9554470fced";
const LINKED: &str = "C0:FF:EE:00:00:01";
/// The owner's invented fleet and test slots: no radio ever answered to them.
const INVENTED: [&str; 3] = [
    "11:22:33:44:55:01",
    "AA:00:00:00:00:01",
    "BB:00:00:00:00:02",
];

fn write(dir: &Path, name: &str, value: &Value) -> PathBuf {
    let path = dir.join(name);
    std::fs::write(&path, value.to_string()).expect("write");
    path
}

/// The owner's own list of links.
fn own(path: PathBuf) -> Location {
    Location { path, named: false }
}

fn by_files(found: Option<&Path>, links: Option<PathBuf>) -> Admitted {
    Admitted::by(&Old::from_files(found, links.map(own).as_ref()))
}

#[test]
fn an_id_a_scan_found_or_a_real_link_made_is_admitted_and_nothing_else() {
    let tmp = tempfile::TempDir::new().unwrap();
    let found = write(
        tmp.path(),
        "discovered_devices.json",
        &json!([{"address": FOUND, "name": "Timoo"}]),
    );
    let links = write(
        tmp.path(),
        "links.json",
        &json!({"links": [
            {"id": LINKED, "args": {"mac": LINKED}},
            {"id": "MOCK_A", "args": {"mock": true, "mac": "MOCK_A"}}
        ]}),
    );
    let all = by_files(Some(&found), Some(links));
    // In either case: wall slots are stored upper-cased.
    for real in [FOUND, LINKED] {
        assert!(all.admits(real) && all.admits(&real.to_uppercase()));
        assert!(all.admits(&real.to_lowercase()), "{real}");
    }
    // A mock link is a test double, not a panel; nor is the wall one.
    for no_panel in ["MOCK_A", "MatrixWall", "", "LAN:not-an-ip"] {
        assert!(!all.admits(no_panel), "{no_panel}");
    }
    for invented in INVENTED {
        assert!(!all.admits(invented), "{invented}");
    }
    // A LAN panel is its IP.
    assert!(all.admits("LAN:192.0.2.40"));
}

/// What the daemon itself knows, with no file to say it.
#[test]
fn a_panel_the_record_knows_or_a_scan_heard_is_admitted() {
    let panels = Panels::default();
    panels.linked(LINKED, &json!({"mac": LINKED}), None);
    // Not every panel sends out a name.
    panels.scanned(&[json!({"address": FOUND, "name": null})]);
    for practice in ["MOCK_A", INVENTED[0]] {
        panels.linked(practice, &json!({"mock": true}), Some("Ditoo".into()));
    }
    let all = panels.admitted();
    assert!(all.admits(LINKED) && all.admits(FOUND));
    assert!(!all.admits("MOCK_A") && !all.admits(INVENTED[0]));
}

/// A panel the record alone still knows: its link was dropped and the page's
/// list is gone.
#[test]
fn a_panel_of_the_record_is_admitted_after_a_restart() {
    let tmp = tempfile::TempDir::new().unwrap();
    let at = || own(tmp.path().join("panels.json"));
    let first = Panels::at(at(), &Old::default());
    first.linked(LINKED, &json!({"mac": LINKED}), None);
    drop(first);
    let all = Panels::at(at(), &Old::default()).admitted();
    assert!(all.admits(LINKED) && !all.admits(FOUND));

    // Damaged, it does not say which panels there were.
    for name in ["panels.json", "panels.prev.json"] {
        std::fs::write(tmp.path().join(name), "{not json").unwrap();
    }
    let all = Panels::at(at(), &Old::default()).admitted();
    assert!(all.admits(FOUND) && !all.admits("MOCK_A"));
    // Nor does one a newer version wrote.
    let newer = write(tmp.path(), "newer.json", &json!({"version": 99}));
    let all = Panels::at(own(newer), &Old::default()).admitted();
    assert!(all.admits(FOUND) && !all.admits("MOCK_A"));
}

/// A layout may place an invented panel, and the record would then let it in
/// everywhere.
#[test]
fn a_placed_panel_is_taken_over_when_it_was_heard() {
    let tmp = tempfile::TempDir::new().unwrap();
    let found = json!([{"address": FOUND}]);
    let list = write(tmp.path(), "discovered_devices.json", &found);
    let layout = json!({"devices": {FOUND: {"x": 1}, INVENTED[0]: {"x": 2}}});
    let placed = |old: &Old| -> Vec<String> {
        let rows = old.placed(&layout).into_iter();
        rows.map(|row| row.address).collect()
    };
    assert_eq!(placed(&Old::from_files(Some(&list), None)), [FOUND]);
    // Which were heard is not known: none is taken now, so all can be later.
    std::fs::write(&list, "{not json").unwrap();
    assert_eq!(
        placed(&Old::from_files(Some(&list), None)),
        Vec::<String>::new()
    );
}

#[test]
fn missing_records_admit_nothing() {
    let tmp = tempfile::TempDir::new().unwrap();
    let absent = |name| tmp.path().join(name);
    let all = by_files(Some(&absent("a.json")), Some(absent("b.json")));
    assert!(!all.admits(FOUND));
}

/// DV.DAMAGEDSTORES: a damaged record admitted nothing, so one bad scan
/// file emptied the layout and the wall, and both files were rewritten
/// without their panels.
#[test]
fn a_damaged_or_unreadable_record_drops_no_real_panel() {
    let tmp = tempfile::TempDir::new().unwrap();
    let bad = tmp.path().join("discovered_devices.json");
    let layout = json!({FOUND: {"x": 1}, LINKED: {"x": 2}, "MOCK_A": {"x": 3}});
    let kept = |all: &Admitted| {
        let mut map = layout.as_object().unwrap().clone();
        assert_eq!(all.retain(&mut map), ["MOCK_A"]);
    };
    std::fs::write(&bad, "{not json").unwrap();
    kept(&by_files(Some(&bad), None));
    assert!(!bad.exists(), "it is put aside");
    // The file is new now, and still not the whole record.
    std::fs::write(&bad, "[]").unwrap();
    kept(&by_files(Some(&bad), None));

    let folder = tmp.path().join("links.json");
    std::fs::create_dir(&folder).unwrap();
    kept(&by_files(None, Some(folder)));
}

/// The owner's `links.json` of 2026-10-31: no links (see the scheduler's
/// fleet-wide disconnect, D.DV2c) and a wall of two test macs. The wall
/// goes; a wall that keeps a real slot keeps it.
#[test]
fn the_test_macs_wall_is_dropped_from_the_owners_links() {
    let all = Admitted {
        addresses: std::iter::once(key(FOUND)).collect(),
        has_gaps: false,
    };
    let wall = |slots: [&str; 2]| -> crate::links::State {
        let spot = json!({"size": 16, "x": 0, "y": 0});
        serde_json::from_value(json!({"links": [], "wall": {"cell_size": 16, "slots": {
            slots[0]: spot, slots[1]: spot
        }}}))
        .unwrap()
    };
    let mut state = wall([INVENTED[1], INVENTED[2]]);
    let dropped = crate::links::drop_unreported_slots(&mut state, &all);
    assert_eq!(dropped.len(), 2, "{dropped:?}");
    assert!(state.wall.is_none(), "a wall of no panel is no wall");

    let mut kept = wall([&FOUND.to_uppercase(), INVENTED[1]]);
    let dropped = crate::links::drop_unreported_slots(&mut kept, &all);
    assert_eq!(dropped, [INVENTED[1]]);
    assert_eq!(kept.wall.map(|w| w.slots.len()), Some(1));
}

#[test]
fn the_scan_files_the_app_calls_whole() {
    store_file::tests::the_shared_shapes(
        "discovered_devices.json",
        crate::panels_import::parse_found,
    );
}
