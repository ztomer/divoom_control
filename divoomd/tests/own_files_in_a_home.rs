//! DV.DAMAGEDSTORES: the daemon's files at their own place in a home.
//!
//! In a test binary of its own, with one test: the place comes from `HOME`,
//! and that belongs to the whole process.

use divoomd::daemon::Daemon;
use divoomd::protocol::make_request;
use divoomd::socket_server::Handler;
use serde_json::{json, Value};
use std::path::Path;

const REAL: &str = "f90d2cc9-420e-65f9-9e06-f9554470fced";
const OTHER: &str = "C0:FF:EE:00:00:01";

fn json_at(path: &Path) -> Value {
    serde_json::from_slice(&std::fs::read(path).expect("read")).expect("JSON")
}

fn keys(map: &Value) -> Vec<&str> {
    let keys = map.as_object().expect("an object").keys();
    keys.map(String::as_str).collect()
}

/// A daemon that starts in this home, and the panels its wall has.
async fn start() -> (Daemon, usize) {
    let mut daemon = Daemon::new();
    daemon.persist_at_home();
    let wall = daemon.links.snapshot().await.wall;
    (daemon, wall.map_or(0, |w| w.slots.len()))
}

#[tokio::test]
async fn a_damaged_scan_file_empties_neither_the_layout_nor_the_wall() {
    let home = tempfile::tempdir().expect("home");
    std::env::set_var("HOME", home.path());
    std::env::remove_var("DIVOOM_LINKS_PATH");
    std::env::remove_var("DIVOOM_TOPOLOGY_PATH");
    std::env::remove_var("DIVOOM_PANELS_PATH");
    let conf = home.path().join(".config").join("divoom-control");
    std::fs::create_dir_all(&conf).expect("plant");
    let found = conf.join("discovered_devices.json");
    let links = conf.join("links.json");
    let layout = conf.join("topology.json");
    let wall = json!({"links": [], "wall": {"cell_size": 16, "slots": {
        REAL: {"x": 0, "y": 0}, OTHER: {"x": 16, "y": 0}
    }}});
    let places = json!({"devices": {REAL: {"x": 1}, OTHER: {"x": 2}}, "rooms": ["Den"]});
    std::fs::write(&links, wall.to_string()).expect("plant");
    std::fs::write(&layout, places.to_string()).expect("plant");

    // Damaged: which panels were found is not known, so both stay.
    std::fs::write(&found, r#"[{"address": "f90d"#).expect("plant");
    let (daemon, slots) = start().await;
    let top = daemon
        .handle(make_request("get_topology", None, None))
        .await;
    assert_eq!(slots, 2);
    assert_eq!(top["topology"], places);
    assert_eq!(json_at(&links), wall, "not written");
    assert_eq!(json_at(&layout), places, "not written");
    assert!(!found.exists(), "it is put aside");

    // The kept copy is gone and the file whole: what no device reported goes,
    // from the memory and from the disk, and is refused by name.
    let kept = std::fs::read_dir(&conf).expect("list").flatten();
    for entry in kept.filter(|e| e.file_name().to_string_lossy().contains(".damaged-")) {
        std::fs::remove_file(entry.path()).expect("the owner deletes it");
    }
    std::fs::write(&found, json!([{"address": REAL}]).to_string()).expect("plant");
    // No lock is to be had: the disk stays as it is, the daemon starts.
    let lock = conf.join(".stores.lock");
    std::fs::remove_file(&lock).expect("made by the first start");
    std::fs::create_dir(&lock).expect("in the way");
    let (daemon, slots) = start().await;
    let top = daemon
        .handle(make_request("get_topology", None, None))
        .await;
    assert_eq!(slots, 1);
    assert_eq!(keys(&top["topology"]["devices"]), [REAL]);
    assert_eq!(json_at(&links), wall);
    assert_eq!(json_at(&layout), places);
    std::fs::remove_dir(&lock).expect("out of the way");

    let (daemon, slots) = start().await;
    assert_eq!(slots, 1);
    assert_eq!(keys(&json_at(&links)["wall"]["slots"]), [REAL]);
    let reply = daemon
        .handle(make_request(
            "set_topology",
            Some(json!({"topology": places})),
            None,
        ))
        .await;
    assert_eq!(reply, json!({"success": true, "dropped": [OTHER]}));
    assert_eq!(keys(&json_at(&layout)["devices"]), [REAL]);

    let slots = wall["wall"]["slots"].as_object().expect("slots").clone();
    daemon.links.remember_wall(slots, 16, &daemon.panels).await;
    assert_eq!(keys(&json_at(&links)["wall"]["slots"]), [REAL]);
    // The older record of the hot channel is carried over the same way.
    let run = json!({"checked_at": 1_793_286_510, "manifest": 3, "downloaded": 3, "served": 3});
    let old = conf.join("hot_update_state.json");
    std::fs::write(&old, json!({REAL: run, OTHER: run}).to_string()).expect("plant");
    divoomd::hot_verdict::migrate(&daemon);
    let verdicts = json_at(&conf.join("hotchannel_state.json"));
    assert_eq!(keys(&verdicts["panels"]), [REAL]);
    assert!(!old.exists(), "it is read once");

    // A backup restored while the daemon runs brings its panels and their
    // places: none of them is taken for an invented one.
    let list = json!([{"address": REAL}, {"address": OTHER}]);
    std::fs::write(&found, list.to_string()).expect("restore");
    std::fs::write(&layout, places.to_string()).expect("restore");
    let top = daemon
        .handle(make_request("get_topology", None, None))
        .await;
    assert_eq!(top["topology"], places);
    assert_eq!(json_at(&layout), places);

    // The daemon's two other files are written whole in the same way.
    for run in 1..=2 {
        divoomd::hotchannel_fetches::record_fetch(18, REAL, &[]).expect("recorded");
        assert_eq!(divoomd::hotchannel_fetches::load_runs().len(), run);
    }
    #[cfg(target_os = "macos")] // the module is: notifications are read there alone
    {
        let rules = vec![("mail".to_string(), 3)];
        divoomd::notification_routing::save_routing_rules(&rules).expect("saved");
        assert_eq!(divoomd::notification_routing::load_routing_rules(), rules);
    }
    let left = std::fs::read_dir(&conf).expect("list").flatten();
    assert!(!left
        .into_iter()
        .any(|e| e.file_name().to_string_lossy().ends_with(".tmp")));
}
