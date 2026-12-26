//! DV.DAMAGEDSTORES: the daemon's own files, `links.json` and
//! `topology.json`, when what is on the disk is not what the daemon wrote.
//!
//! A damaged file read as "nothing saved", and the next write went over it:
//! the panels or the layout in it were gone for good. A damaged one is put
//! aside under a dated name now, a file that cannot be read is left alone, and
//! a change is made to what is on the disk at that moment.

use divoomd::daemon::Daemon;
use divoomd::links;
use divoomd::protocol::make_request;
use divoomd::socket_server::Handler;
use serde_json::{json, Value};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};

fn daemon_with_list(path: &Path) -> Daemon {
    let mut daemon = Daemon::new();
    let list = links::Location {
        path: path.to_path_buf(),
        named: true,
    };
    daemon.persist(None, Some(list));
    daemon
}

async fn link(daemon: &Daemon, id: &str) {
    let reply = daemon
        .handle(make_request(
            "connect",
            Some(json!({"mock": true, "mac": id})),
            None,
        ))
        .await;
    assert_eq!(reply["success"], json!(true), "{reply}");
}

fn json_at(path: &Path) -> Value {
    serde_json::from_slice(&std::fs::read(path).expect("read")).expect("JSON")
}

fn linked(path: &Path) -> Vec<String> {
    json_at(path)["links"]
        .as_array()
        .expect("links")
        .iter()
        .map(|l| l["id"].as_str().expect("id").to_string())
        .collect()
}

/// What was put aside for `path`, sorted by content.
fn aside(path: &Path) -> Vec<String> {
    let stem = path.file_stem().expect("stem").to_str().expect("text");
    let mut found: Vec<String> = std::fs::read_dir(path.parent().expect("dir"))
        .expect("dir")
        .map(|e| e.expect("entry").path())
        .filter(|p| {
            let name = p.file_name().unwrap().to_str().unwrap();
            name.starts_with(&format!("{stem}.damaged-2")) && name.ends_with("Z.json")
                || name.starts_with(&format!("{stem}.damaged-2")) && name.ends_with("Z-2.json")
        })
        .map(|p| std::fs::read_to_string(p).expect("read"))
        .collect();
    found.sort();
    found
}

#[tokio::test]
async fn a_damaged_list_of_links_is_kept_and_a_second_one_beside_it() {
    let dir = tempfile::tempdir().expect("dir");
    let path = dir.path().join("links.json");
    let first = r#"{"links":[{"id":"THE_OLD_PANEL","args":{"#;
    std::fs::write(&path, first).expect("plant");

    let daemon = daemon_with_list(&path);
    link(&daemon, "DEV_A").await;
    assert_eq!(linked(&path), ["DEV_A"], "the daemon started and saves");
    assert_eq!(aside(&path), [first]);

    // JSON, and not a list of links.
    let second = r#"{"links": "none"}"#;
    std::fs::write(&path, second).expect("plant");
    let daemon = daemon_with_list(&path);
    link(&daemon, "DEV_B").await;
    assert_eq!(linked(&path), ["DEV_B"]);
    assert_eq!(aside(&path), [second, first]);
}

#[tokio::test]
async fn a_list_of_links_that_cannot_be_read_is_left_as_it_is() {
    let dir = tempfile::tempdir().expect("dir");
    let path = dir.path().join("links.json");
    let text = r#"{"links":[{"id":"THE_OLD_PANEL","args":{}}]}"#;
    std::fs::write(&path, text).expect("plant");
    let allow = |mode| std::fs::set_permissions(&path, std::fs::Permissions::from_mode(mode));
    allow(0o000).expect("close it");

    let daemon = daemon_with_list(&path);
    link(&daemon, "DEV_A").await;

    allow(0o600).expect("open it");
    assert_eq!(std::fs::read_to_string(&path).expect("read"), text);
    assert_eq!(aside(&path), Vec::<String>::new());

    // Readable again: the next link is saved beside the old one, and so is
    // the one that could not be saved.
    link(&daemon, "DEV_B").await;
    let mut ids = linked(&path);
    ids.sort();
    assert_eq!(ids, ["DEV_A", "DEV_B", "THE_OLD_PANEL"]);
}

/// The page restores a backup while the daemon runs: the daemon's next save
/// was its own copy from memory, over the restored list.
#[tokio::test]
async fn a_list_written_by_another_program_keeps_its_links() {
    let dir = tempfile::tempdir().expect("dir");
    let path = dir.path().join("links.json");
    let daemon = daemon_with_list(&path);
    link(&daemon, "DEV_A").await;

    let restored = json!({"links": [
        {"id": "DEV_A", "args": {"mac": "DEV_A", "mock": true}},
        {"id": "RESTORED", "args": {"mac": "RESTORED", "mock": true}}
    ]});
    std::fs::write(&path, restored.to_string()).expect("restore");

    link(&daemon, "DEV_B").await;
    assert_eq!(linked(&path), ["DEV_A", "RESTORED", "DEV_B"]);
    assert!(daemon.links.remembers("RESTORED").await);
}

async fn place(daemon: &Daemon, panel: &str) -> Value {
    daemon
        .handle(make_request(
            "set_topology",
            Some(json!({"topology": {"devices": {panel: {"x": 1, "y": 2}}}})),
            None,
        ))
        .await
}

fn placed(path: &Path) -> Vec<String> {
    let top = json_at(path);
    let mut ids: Vec<String> = top["devices"]
        .as_object()
        .unwrap()
        .keys()
        .cloned()
        .collect();
    ids.sort();
    ids
}

/// One test, in order: the layout's file is named by an environment variable,
/// and that belongs to the whole process.
#[tokio::test(flavor = "multi_thread")]
async fn a_damaged_or_unreadable_layout_is_never_written_over() {
    let dir = tempfile::tempdir().expect("dir");
    let path: PathBuf = dir.path().join("topology.json");
    std::env::set_var("DIVOOM_TOPOLOGY_PATH", &path);
    let daemon = std::sync::Arc::new(Daemon::new());

    // Damaged: kept aside, and the daemon answers with the default rooms.
    let first = r#"{"devices": {"THE_OLD_PLACE": {"x": 4"#;
    std::fs::write(&path, first).expect("plant");
    let reply = daemon
        .handle(make_request("get_topology", None, None))
        .await;
    assert_eq!(reply["topology"]["rooms"], json!(["Desk", "Shelf", "Wall"]));
    assert_eq!(aside(&path), [first]);
    assert_eq!(place(&daemon, "P1").await["success"], json!(true));
    assert_eq!(placed(&path), ["P1"]);

    // A second one, met by a change this time, and not JSON's fault: a layout
    // is an object of objects.
    let second = r#"{"devices": ["THE_OLD_PLACE"]}"#;
    std::fs::write(&path, second).expect("plant");
    assert_eq!(place(&daemon, "P2").await["success"], json!(true));
    assert_eq!(placed(&path), ["P2"]);
    assert_eq!(aside(&path), [second, first]);

    // Not readable: not damaged. The change is refused with the reason.
    let text = std::fs::read_to_string(&path).expect("read");
    let allow = |mode| std::fs::set_permissions(&path, std::fs::Permissions::from_mode(mode));
    allow(0o000).expect("close it");
    let reply = place(&daemon, "P3").await;
    allow(0o600).expect("open it");
    assert_eq!(reply["success"], json!(false), "{reply}");
    let why = reply["error"].as_str().expect("a reason");
    assert!(why.contains("topology.json"), "{why}");
    assert!(why.contains("Permission denied"), "{why}");
    assert_eq!(std::fs::read_to_string(&path).expect("read"), text);
    assert_eq!(aside(&path).len(), 2);

    // A layout this daemon could not read back is refused, not saved.
    let reply = daemon
        .handle(make_request(
            "set_topology",
            Some(json!({"topology": {"devices": ["P4"]}})),
            None,
        ))
        .await;
    assert_eq!(reply["code"], json!("bad_request"), "{reply}");
    assert_eq!(std::fs::read_to_string(&path).expect("read"), text);

    // Two clients at once: each change is made to the other's result.
    let mut clients = tokio::task::JoinSet::new();
    for n in 0..24 {
        let daemon = daemon.clone();
        clients.spawn(async move { place(&daemon, &format!("C{n:02}")).await });
    }
    while let Some(reply) = clients.join_next().await {
        assert_eq!(reply.expect("ran")["success"], json!(true));
    }
    assert_eq!(placed(&path).len(), 25);
    std::env::remove_var("DIVOOM_TOPOLOGY_PATH");
}
