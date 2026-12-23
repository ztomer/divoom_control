//! DV.PANELREGISTRY: the daemon's record of the panels, at its own place in a
//! home.
//!
//! In a test binary of its own, with one test: the place comes from `HOME`,
//! and that belongs to the whole process.

use divoomd::daemon::Daemon;
use divoomd::protocol::make_request;
use divoomd::socket_server::Handler;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};

/// Placed on the canvas and in no list of links: what a wall is laid out from
/// before its panels are on.
const PLACED: &str = "f90d2cc9-420e-65f9-9e06-f9554470fced";
const LINKED: &str = "5c1c2e4e-0d1c-4c7a-8f4a-6a1c0a4b7f10";
/// Its link was made with the address alone.
const UNNAMED: &str = "C0:FF:EE:00:00:01";
const SHELF: &str = "C0:FF:EE:00:00:02";
/// Heard by a scan, and nobody's.
const NEIGHBOUR: &str = "C0:FF:EE:00:00:09";

fn start() -> Daemon {
    let mut daemon = Daemon::new();
    daemon.persist_links(divoomd::links::resolve_location().expect("a home"));
    daemon.persist_panels(divoomd::panels_store::resolve_location());
    daemon
}

async fn ask(daemon: &Daemon, command: &str, args: Value) -> Value {
    daemon.handle(make_request(command, Some(args), None)).await
}

fn screen<'a>(topology: &'a Value, id: &str) -> &'a Value {
    let screens = topology["screens"].as_array().expect("screens");
    let mut found = screens.iter().filter(|s| s["mac"] == json!(id));
    found.next().expect("the panel is listed")
}

fn record(path: &Path) -> Value {
    serde_json::from_slice(&std::fs::read(path).expect("read")).expect("JSON")
}

fn damaged(conf: &Path) -> Vec<PathBuf> {
    let all = std::fs::read_dir(conf).expect("list").flatten();
    let mut kept: Vec<_> = all
        .map(|e| e.path())
        .filter(|p| p.to_string_lossy().contains("panels.damaged-"))
        .collect();
    kept.sort();
    kept
}

#[tokio::test]
async fn a_panel_keeps_its_model_and_name_while_it_is_off() {
    let home = tempfile::tempdir().expect("home");
    std::env::set_var("HOME", home.path());
    for named in ["LINKS", "TOPOLOGY", "PANELS"] {
        std::env::remove_var(format!("DIVOOM_{named}_PATH"));
    }
    let conf = home.path().join(".config").join("divoom-control");
    std::fs::create_dir_all(&conf).expect("plant");
    let plant = |name: &str, value: Value| {
        std::fs::write(conf.join(name), value.to_string()).expect("plant");
    };
    let seen = |address: &str, name: &str| {
        json!({"address": address, "name": name, "first_seen": 1_760_000_000.5,
               "last_seen": 1_766_000_000.25})
    };
    plant(
        "discovered_devices.json",
        json!([
            seen(PLACED, "Tivoo-Max-audio"),
            seen(LINKED, "Timoo-light-4"),
            seen(UNNAMED, "Ditoo-Plus-1"),
            seen(NEIGHBOUR, "Pixoo-9"),
        ]),
    );
    plant(
        "links.json",
        json!({"links": [
            {"id": LINKED, "args": {"mac": LINKED, "device_name": "Timoo-light-4"}},
            {"id": UNNAMED, "args": {"mac": UNNAMED}},
            {"id": SHELF, "args": {"mac": SHELF, "device_name": "Pixoo64-shelf"}},
        ]}),
    );
    plant(
        "topology.json",
        json!({"devices": {PLACED: {"x": 1, "y": 2, "room": "Den"}}, "rooms": ["Den"]}),
    );

    let daemon = start();
    let top = ask(&daemon, "get_topology", json!({})).await;
    let placed = screen(&top, PLACED);
    assert_eq!(placed["connected"], json!(false), "{placed}");
    assert_eq!(placed["model"], json!("TivooMax"), "{placed}");
    assert_eq!(placed["width"], json!(16), "{placed}");
    assert_eq!(placed["model_source"], json!("name"), "{placed}");
    assert_eq!(
        placed["chassis"],
        divoomd::panel_model::chassis_of(Some("TivooMax")),
        "{placed}"
    );
    assert_ne!(placed["chassis"]["family"], json!("panel"), "{placed}");

    // The link that carries no name has the one the scan heard.
    let args = json!({"mac": UNNAMED});
    let shown = ask(&daemon, "screen_previews", args).await;
    assert_eq!(shown["devices"][0]["name"], json!("Ditoo-Plus-1"));
    assert_eq!(shown["devices"][0]["model"], json!("DitooPlus"));

    // Four panels, each with a model; the neighbour's is none of them.
    let file = conf.join("panels.json");
    let panels = record(&file)["panels"].as_array().expect("panels").clone();
    assert_eq!(panels.len(), 4, "{panels:?}");
    assert!(panels.iter().all(|p| p["model"].is_string()), "{panels:?}");
    assert!(!format!("{panels:?}").contains(NEIGHBOUR));
    assert_eq!(placed["panel"], panels[3]["id"], "{placed}");
    assert_eq!(panels[3]["first_seen"], json!("2025-10-09T08:53:20Z"));

    // A second start changes no byte.
    let first = std::fs::read(&file).expect("read");
    drop(daemon);
    drop(start());
    assert_eq!(std::fs::read(&file).expect("read"), first);

    // Damaged: every byte is kept, the copy from before the last change is
    // used, and the status names the file.
    let daemon = start();
    let args = json!([{"address": PLACED, "name": "Tivoo-Max-audio"}]);
    daemon.panels.scanned(args.as_array().expect("a list"));
    drop(daemon);
    std::fs::write(&file, b"{\"version\": 1, \"pan").expect("damage");
    let daemon = start();
    let kept = damaged(&conf);
    assert_eq!(kept.len(), 1, "{kept:?}");
    let bytes = std::fs::read(&kept[0]).expect("read");
    assert_eq!(bytes, b"{\"version\": 1, \"pan");
    assert_eq!(std::fs::read(&file).expect("read"), first);
    let top = ask(&daemon, "get_topology", json!({})).await;
    assert_eq!(screen(&top, PLACED)["model"], json!("TivooMax"));
    let status = ask(&daemon, "get_status", json!({})).await;
    assert_eq!(
        status["panel_record"],
        json!({"damaged_files": [kept[0]], "refused": null})
    );
    drop(daemon);

    // A second damaged file does not go over the first.
    std::fs::write(&file, b"[]").expect("damage");
    drop(start());
    assert_eq!(damaged(&conf).len(), 2);

    let named = conf.join("named.json");
    std::env::set_var("DIVOOM_PANELS_PATH", &named);
    let location = divoomd::panels_store::resolve_location().expect("a place");
    assert!(location.named);
    assert_eq!(location.path, named);
}
