use super::*;
use crate::panels_import::{Row, Sighting};
use crate::panels_record::{Panel, VERSION};
use std::collections::BTreeMap;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};

const A: &str = "f90d2cc9-420e-65f9-9e06-f9554470fced";
const B: &str = "C0:FF:EE:00:00:01";
const C: &str = "LAN:192.0.2.7";

/// In a list of links that was taken over before.
const LATE: &str = "C0:FF:EE:00:00:03";

/// Breaks a rule in a list of panels.
type Break = fn(&mut Vec<Panel>);

/// A folder for the file, and where it goes.
fn place() -> (tempfile::TempDir, PathBuf) {
    let dir = tempfile::tempdir().expect("a folder");
    let path = dir.path().join("panels.json");
    (dir, path)
}

fn open(path: &Path, named: bool, old: &Old) -> Panels {
    let path = path.to_path_buf();
    Panels::at(Location { path, named }, old)
}

fn on_disk(path: &Path) -> Record {
    serde_json::from_slice(&std::fs::read(path).expect("read")).expect("a record")
}

fn link(panels: &Panels, address: &str, name: &str) {
    panels.linked(address, &json!({"mac": address, "device_name": name}), None);
}

fn row(address: &str, name: Option<&str>) -> Row {
    Row {
        address: address.to_string(),
        mock: false,
        name: name.map(str::to_string),
    }
}

fn names(record: &Record) -> Vec<&str> {
    record.panels.iter().map(|p| p.name.as_str()).collect()
}

fn mode(path: &Path, mode: u32) {
    let mode = std::fs::Permissions::from_mode(mode);
    std::fs::set_permissions(path, mode).expect("chmod");
}

#[test]
fn the_older_files_are_taken_over_once() {
    let (_dir, path) = place();
    let sighting = |last: &str| Sighting {
        name: "Ditoo-Plus-1".to_string(),
        first_seen: Some("2025-01-01T00:00:00Z".to_string()),
        last_seen: Some(last.to_string()),
    };
    let mut old = Old {
        panels: vec![
            (
                "links.json:panels",
                vec![
                    row(A, Some("Timoo-light-4")),
                    row(C, None),
                    Row {
                        mock: true,
                        ..row(A, Some("Practice"))
                    },
                    row("not an address", Some("Timoo")),
                    row("aa:bb:cc:dd:ee:ff", Some("Practice")),
                ],
            ),
            ("topology.json:panels", Vec::new()),
        ],
        found: BTreeMap::from([(B.to_lowercase(), sighting("2025-02-01T00:00:00Z"))]),
        has_gaps: false,
    };
    let panels = open(&path, false, &old);
    let first = on_disk(&path);
    assert_eq!(names(&first), ["Timoo-light-4", ""]);
    assert_eq!(first.panels[0].model.as_deref(), Some("TIMOO"));
    assert_eq!(first.panels[1].model, None);
    let taken: Vec<_> = first.imported.keys().collect();
    assert_eq!(taken, ["links.json:panels"], "an empty file is not done");
    drop(panels);

    // The layout has its panel now; the links were taken, and are not again.
    old.panels[0].1.push(row(LATE, Some("Pixoo64-late")));
    old.panels[1].1.extend([row(B, None), row(A, None)]);
    let panels = open(&path, false, &old);
    let late = panels.facts(LATE, None);
    assert_eq!((late.id, late.what.pixels), (None, Some(64)));
    drop(panels);
    let second = on_disk(&path);
    assert_eq!(names(&second), ["Timoo-light-4", "", "Ditoo-Plus-1"]);
    assert_eq!(second.panels[0], first.panels[0]);
    assert_eq!(
        second.panels[2].last_seen.as_deref(),
        Some("2025-02-01T00:00:00Z")
    );

    // An older sighting than the record's says nothing new.
    old.found = BTreeMap::from([(B.to_string(), sighting("2024-02-01T00:00:00Z"))]);
    drop(open(&path, false, &old));
    assert_eq!(on_disk(&path), second);
}

#[test]
fn what_a_scan_hears_is_no_panel_but_is_described() {
    let (_dir, path) = place();
    let panels = open(&path, false, &Old::default());
    panels.scanned(&[
        json!({"address": B, "name": "Pixoo64-x"}),
        json!({"address": A, "name": null}),
    ]);
    assert_eq!(panels.snapshot(), Record::default());
    assert!(!path.exists(), "nothing to write");
    let facts = panels.facts(&B.to_lowercase(), None);
    assert_eq!((facts.id, facts.what.pixels), (None, Some(64)));
    assert_eq!(facts.name, "Pixoo64-x");
    assert_eq!(panels.facts(A, None).what.source, "unknown");

    // Its link makes it one, by the name the scan heard.
    panels.linked(B, &json!({"mac": B}), None);
    assert_eq!(names(&on_disk(&path)), ["Pixoo64-x"]);
    let before = on_disk(&path);
    panels.scanned(&[json!({"address": B, "name": "Desk"})]);
    let after = on_disk(&path);
    assert_eq!(names(&after), ["Desk"]);
    assert_eq!(after.panels[0].model, before.panels[0].model);
    assert_eq!(after.panels[0].id, before.panels[0].id);
}

#[test]
fn a_practice_panel_is_written_to_a_named_file_only() {
    let mock = json!({"mock": true, "name": "Ditoo-Plus"});
    for named in [false, true] {
        let (_dir, path) = place();
        let panels = open(&path, named, &Old::default());
        panels.linked("MOCK_1", &mock, None);
        assert_eq!(path.exists(), named);
        link(&panels, A, "Timoo");
        assert_eq!(on_disk(&path).panels.len(), 1 + usize::from(named));
        assert_eq!(panels.snapshot().panels.len(), 2);
        assert_eq!(panels.facts("MOCK_1", None).what.model, Some("DitooPlus"));

        // Linked again as another model, it is that one.
        let other = json!({"mock": true, "name": "SomethingElse"});
        panels.linked("MOCK_1", &other, None);
        assert_eq!(panels.facts("MOCK_1", None).what.source, "unknown");
    }
}

#[test]
fn a_practice_link_says_nothing_about_a_real_panel() {
    let panels = Panels::default();
    link(&panels, B, "Timoo");
    let before = panels.snapshot();
    panels.linked(B, &json!({"mock": true, "name": "Ditoo-Plus"}), None);
    assert_eq!(panels.snapshot(), before);

    // And a real one takes the place of a practice panel.
    panels.linked(A, &json!({"mock": true, "name": "Ditoo-Plus"}), None);
    link(&panels, A, "Timoo");
    let after = panels.snapshot();
    assert_eq!(names(&after), ["Timoo", "Timoo 2"]);
    assert!(after.panels.iter().all(|p| !p.is_practice()));
    panels.linked("no address", &json!({}), None);
    assert_eq!(panels.snapshot(), after);
}

#[test]
fn two_changes_at_once_are_both_kept() {
    let (_dir, path) = place();
    let panels = open(&path, false, &Old::default());
    link(&panels, A, "Timoo");
    link(&panels, B, "Ditoo-Plus");
    let before = on_disk(&path).rev;
    let start = std::sync::Barrier::new(2);
    std::thread::scope(|threads| {
        for (at, name) in [(0, "Left"), (1, "Right")] {
            let (panels, start) = (&panels, &start);
            threads.spawn(move || {
                start.wait();
                panels.change("a name", |r| {
                    r.panels[at].name = name.to_string();
                })
            });
        }
    });
    let after = on_disk(&path);
    assert_eq!(names(&after), ["Left", "Right"]);
    assert_eq!(after.rev, before + 2);
    assert_eq!(after, panels.snapshot());
}

#[test]
fn a_change_that_is_not_written_is_not_made() {
    let (dir, path) = place();
    let panels = open(&path, false, &Old::default());
    link(&panels, A, "Timoo");
    let before = panels.snapshot();
    let rename = |r: &mut Record| r.panels[0].name = "Desk".to_string();

    mode(dir.path(), 0o500);
    let refused = panels.change("a name", rename);
    mode(dir.path(), 0o700);
    let why = refused.expect_err("the folder takes no file");
    assert!(why.contains("not changed (a name)"), "{why}");
    assert_eq!(panels.snapshot(), before);
    assert_eq!(on_disk(&path), before);
    assert!(panels.status()["refused"].is_string());

    let broken = panels.change("no address", |r| r.panels[0].addresses.clear());
    assert!(broken.is_err_and(|e| e.contains("has no address")));
    assert_eq!(panels.snapshot(), before);

    panels.change("a name", rename).expect("it is written now");
    assert_eq!(names(&on_disk(&path)), ["Desk"]);
    assert!(panels.status()["refused"].is_null());
}

#[test]
fn a_file_that_is_not_ours_to_write_is_left_as_it_is() {
    let newer = json!({"version": VERSION + 1, "walls": []}).to_string();
    for (text, bits, says) in [
        (newer.as_str(), 0o600, "newer version"),
        ("{}", 0o000, "cannot be read"),
    ] {
        let (dir, path) = place();
        std::fs::write(&path, text).expect("plant");
        mode(&path, bits);
        let panels = open(&path, false, &Old::default());
        let refused = panels.status()["refused"].to_string();
        assert!(refused.contains(says), "{refused}");
        let why = panels.change("a link", |r| {
            let address = Address::parse(A).expect("an address");
            r.panel_for(address, None);
        });
        assert!(why.is_err_and(|e| e.contains(says)));
        assert_eq!(panels.snapshot(), Record::default());
        mode(&path, 0o600);
        assert_eq!(std::fs::read_to_string(&path).expect("read"), text);
        let files = std::fs::read_dir(dir.path()).expect("list").flatten();
        let moved = files.filter(|f| f.file_name().to_string_lossy().contains("damaged"));
        assert_eq!(moved.count(), 0);
    }
}

#[test]
fn the_copy_before_the_last_change_is_used_and_without_one_the_list_is_empty() {
    let (dir, path) = place();
    let panels = open(&path, false, &Old::default());
    link(&panels, A, "Timoo");
    let good = on_disk(&path);
    panels
        .change("a name", |r| r.panels[0].name = "Desk".to_string())
        .expect("written");
    drop(panels);
    std::fs::write(&path, "damaged").expect("damage");
    let panels = open(&path, false, &Old::default());
    assert_eq!(panels.snapshot(), good);
    assert_eq!(on_disk(&path), good);
    drop(panels);

    std::fs::write(&path, "damaged").expect("damage");
    std::fs::write(dir.path().join("panels.prev.json"), "too").expect("damage");
    let panels = open(&path, false, &Old::default());
    assert_eq!(panels.snapshot(), Record::default());
    let kept = panels.status()["damaged_files"].as_array().map(Vec::len);
    assert_eq!(kept, Some(3));
}

#[test]
fn a_second_daemon_reads_and_does_not_write() {
    let (_dir, path) = place();
    let first = open(&path, false, &Old::default());
    link(&first, A, "Timoo");
    let second = open(&path, false, &Old::default());
    assert_eq!(names(&second.snapshot()), ["Timoo"]);
    link(&second, B, "Ditoo-Plus");
    assert_eq!(second.snapshot(), first.snapshot());
    assert_eq!(second.facts(B, None).what.model, Some("DitooPlus"));
    let refused = second.status()["refused"].to_string();
    assert!(refused.contains("another Divoom"), "{refused}");

    // Damaged under both: the second one leaves the writing to the first.
    link(&first, A, "Timoo-1");
    std::fs::write(&path, "damaged").expect("damage");
    let third = open(&path, false, &Old::default());
    assert_eq!(names(&third.snapshot()), ["Timoo"]);
    assert!(!path.exists());
    link(&first, A, "Timoo-2");
    assert_eq!(names(&on_disk(&path)), ["Timoo-2"]);

    drop(first);
    link(&second, B, "Ditoo-Plus");
    assert_eq!(names(&on_disk(&path)), ["Timoo-2", "Ditoo-Plus"]);
}

#[test]
fn without_a_lock_the_panels_are_not_changed() {
    let (_dir, file) = place();
    std::fs::write(&file, "no folder").expect("plant");
    let panels = open(&file.join("panels.json"), false, &Old::default());
    link(&panels, A, "Timoo");
    assert_eq!(panels.snapshot(), Record::default());
    let refused = panels.status()["refused"].to_string();
    assert!(refused.contains("cannot be locked"), "{refused}");
}

#[test]
fn an_edit_by_hand_is_kept() {
    let (_dir, path) = place();
    let panels = open(&path, false, &Old::default());
    link(&panels, A, "Timoo");
    let mut edited = on_disk(&path);
    edited.panels[0].name = "Desk".to_string();
    edited.panels[0].name_by = By::Owner;
    let text = serde_json::to_string(&edited).expect("text");
    std::fs::write(&path, text).expect("edit");
    link(&panels, A, "Timoo-2");
    link(&panels, B, "Ditoo-Plus");
    assert_eq!(names(&on_disk(&path)), ["Desk", "Ditoo-Plus"]);
    assert_eq!(panels.facts(A, Some("Timoo-3")).name, "Desk");
    assert_eq!(panels.facts(B, Some("Shelf")).name, "Shelf");
}

#[test]
fn the_owner_says_which_model_a_panel_is() {
    let panels = Panels::default();
    link(&panels, A, "Timoo");
    let say = |model: &str| {
        panels.change("a model", |r| {
            r.panels[0].model = Some(model.to_string());
            r.panels[0].model_by = Some(By::Owner);
        })
    };
    say("Pixoo64Wifi").expect("changed");
    link(&panels, A, "Ditoo-Plus");
    let what = panels.facts(A, None).what;
    assert_eq!((what.pixels, what.source), (Some(64), "owner"));
    // One this version has not heard of is not damage: the name says it.
    say("Pixoo128").expect("changed");
    let what = panels.facts(A, None).what;
    assert_eq!((what.model, what.source), (Some("DitooPlus"), "name"));
}

#[test]
fn a_record_that_breaks_a_rule_is_refused() {
    let panels = Panels::default();
    link(&panels, A, "Timoo");
    link(&panels, B, "Ditoo-Plus");
    link(&panels, C, "");
    let cases: [(&str, Break); 5] = [
        ("one id", |all| all[1].id = all[0].id.clone()),
        ("not p-", |all| {
            all[0].id = serde_json::from_value(json!(B)).expect("text");
        }),
        ("two panels", |all| {
            all[1].addresses.push(Address::Ble {
                value: A.to_string(),
            });
        }),
        ("of its kind", |all| {
            all[2].addresses = vec![Address::Lan { ip: B.to_string() }];
        }),
        ("who gave it", |all| all[0].model_by = None),
    ];
    let before = panels.snapshot();
    for (says, broken) in cases {
        let why = panels.change("a test", |r| broken(&mut r.panels));
        assert!(why.is_err_and(|e| e.contains(says)), "{says}");
    }
    assert_eq!(panels.snapshot(), before);
}

#[test]
fn an_address_is_kept_as_its_kind() {
    let kinds = [
        (A, "ble"),
        (B, "mac"),
        ("hci0/dev_C0_FF_EE_00_00_01", "bluez"),
        (C, "lan"),
    ];
    for (text, kind) in kinds {
        let address = Address::parse(text).expect(text);
        let saved = serde_json::to_value(&address).expect("JSON");
        assert_eq!(saved["kind"], json!(kind));
        let panels = Panels::default();
        link(&panels, text, "Timoo");
        assert!(panels.facts(text, None).id.is_some(), "{text}");
    }
    assert_eq!(Address::parse("SCREEN_A"), None);
}
