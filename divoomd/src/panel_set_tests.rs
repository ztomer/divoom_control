//! DV.PANELREGISTRY: the owner answers "Which model is it?". No radio, no
//! cloud.

use crate::daemon::Daemon;
use crate::links::Location;
use crate::panels::Panels;
use crate::panels_import::Old;
use crate::protocol::make_request;
use crate::socket_server::Handler;
use base64::Engine;
use serde_json::{json, Value};
use std::path::Path;

const PANEL: &str = "C0:FF:EE:00:00:01";

async fn ask(d: &Daemon, command: &str, args: Value) -> Value {
    d.handle(make_request(command, Some(args), None)).await
}

async fn say(d: &Daemon, model: Value) -> Value {
    ask(d, "panel_set", json!({"address": PANEL, "model": model})).await
}

/// A daemon that keeps its record in `file`, with a practice panel linked as
/// `name`.
async fn started(file: &Path, name: &str) -> Daemon {
    let mut d = Daemon::new();
    let location = Location {
        path: file.to_path_buf(),
        named: true,
    };
    d.panels = Panels::at(location, &Old::default());
    let args = json!({"mock": true, "mac": PANEL, "name": name});
    let reply = ask(&d, "connect", args).await;
    assert_eq!(reply["success"], json!(true), "{reply}");
    d
}

async fn show_art(d: &Daemon, edge: u32) -> Value {
    let img = image::RgbImage::from_pixel(edge, edge, image::Rgb([255, 0, 0]));
    let mut png = std::io::Cursor::new(Vec::new());
    image::DynamicImage::ImageRgb8(img)
        .write_to(&mut png, image::ImageFormat::Png)
        .expect("a png");
    let png = base64::engine::general_purpose::STANDARD.encode(png.into_inner());
    let call = json!({"method": "display.show_image", "args": [], "mac": PANEL,
                      "kwargs": {"art": "pixel"}, "blobs": {"0": png}});
    ask(d, "device_call", call).await
}

async fn status(d: &Daemon) -> Value {
    ask(d, "device_status", json!({"mac": PANEL})).await
}

#[tokio::test]
async fn the_owners_answer_gives_a_panel_its_size_and_is_kept() {
    let dir = tempfile::tempdir().expect("dir");
    let file = dir.path().join("panels.json");
    let d = started(&file, "SomethingElse").await;
    let refused = show_art(&d, 64).await;
    assert_eq!(refused["success"], json!(false), "{refused}");

    let mut events = d.tx.subscribe();
    let reply = say(&d, json!("Pixoo64Wifi")).await;
    assert_eq!(reply["success"], json!(true), "{reply}");
    assert_eq!(reply["address"], json!(PANEL), "{reply}");
    assert_eq!(
        (&reply["width"], &reply["model_source"]),
        (&json!(64), &json!("owner"))
    );
    // The page asks what every panel is when it hears this one.
    let event = events.try_recv().expect("the clients are told");
    assert_eq!(event["type"], json!("owned_devices"), "{event}");
    let shown = show_art(&d, 64).await;
    assert_eq!(shown["success"], json!(true), "{shown}");
    let gallery = crate::cloud_cmds::gallery_size(&d, &json!({"mac": PANEL})).await;
    assert_eq!(gallery, Ok((4, Some(64))));
    drop(d);

    let d = started(&file, "SomethingElse").await;
    assert_eq!(status(&d).await["model_source"], json!("owner"));
    let shown = show_art(&d, 64).await;
    assert_eq!(shown["success"], json!(true), "after a restart: {shown}");
    let small = show_art(&d, 16).await;
    assert_eq!(small["code"], json!("art_not_native"), "{small}");
}

#[tokio::test]
async fn a_name_heard_later_does_not_clear_the_answer_and_taking_it_back_does() {
    // A practice panel and one that is not.
    for args in [json!({"mock": true}), json!({})] {
        let d = Daemon::new();
        d.panels.linked(PANEL, &args, Some("Kitchen".to_string()));
        say(&d, json!("Pixoo64Wifi")).await;
        d.panels
            .scanned(&[json!({"address": PANEL, "name": "Timoo-light"})]);
        let what = d.panels.facts(PANEL, None).what;
        assert_eq!((what.pixels, what.source), (Some(64), "owner"), "{args}");

        let back = say(&d, Value::Null).await;
        assert_eq!(back["model"], json!("TIMOO"), "{back}");
        assert_eq!(back["model_source"], json!("name"), "{back}");
        // Taken back twice: what the name told stays, whatever it is now.
        d.panels
            .change("a test", |r| {
                r.panels[0].heard_name = Some("Desk".to_string());
            })
            .expect("changed");
        assert_eq!(say(&d, Value::Null).await["model"], json!("TIMOO"));
    }
}

#[tokio::test]
async fn taking_the_answer_back_brings_the_question_back() {
    let d = Daemon::new();
    d.panels.linked(PANEL, &json!({}), None);
    assert_eq!(say(&d, json!("Pixoo")).await["width"], json!(16));
    let back = say(&d, Value::Null).await;
    assert_eq!(back["model_source"], json!("unknown"), "{back}");
    assert_eq!(back["width"], Value::Null, "{back}");
}

#[tokio::test]
async fn what_cannot_be_kept_is_refused_with_its_reason_and_the_file_stays() {
    let dir = tempfile::tempdir().expect("dir");
    let file = dir.path().join("panels.json");
    let d = started(&file, "SomethingElse").await;
    let before = std::fs::read(&file).expect("written");
    let mut events = d.tx.subscribe();
    let stranger = "C0:FF:EE:00:00:02";
    let cases = [
        (
            json!({"address": PANEL, "model": "Pixoo128"}),
            "bad_request",
            "'Pixoo128'",
        ),
        (
            json!({"address": stranger, "model": "Pixoo"}),
            "unknown_device",
            stranger,
        ),
        (
            json!({"address": PANEL, "model": "Pixoo", "name": "Desk"}),
            "bad_request",
            "'name'",
        ),
        (json!({"address": PANEL}), "bad_request", "'model'"),
        (
            json!({"address": PANEL, "model": 64}),
            "bad_request",
            "'model'",
        ),
        (json!({"model": "Pixoo"}), "bad_request", "'address'"),
    ];
    for (args, code, word) in cases {
        let reply = ask(&d, "panel_set", args.clone()).await;
        assert_eq!(reply["code"], json!(code), "{args}: {reply}");
        let why = reply["error"].as_str().unwrap_or_default();
        assert!(why.contains(word), "{args}: {why}");
        assert_eq!(std::fs::read(&file).expect("read"), before, "{args}");
    }

    // A record this version may not write over.
    std::fs::write(&file, r#"{"version": 99}"#).expect("a newer version's");
    let reply = say(&d, json!("Pixoo")).await;
    assert_eq!(reply["code"], json!("internal"), "{reply}");
    let why = reply["error"].as_str().unwrap_or_default();
    assert!(why.contains("not changed (its model)"), "{why}");
    let on_disk = std::fs::read_to_string(&file).expect("read");
    assert_eq!(on_disk, r#"{"version": 99}"#);
    assert_eq!(status(&d).await["model_source"], json!("unknown"));
    assert!(
        events.try_recv().is_err(),
        "nothing changed, nobody is told"
    );
}

/// A second daemon on one home links panels and may not write them down. That
/// is why the panel is not known, and the owner is told so.
#[tokio::test]
async fn a_panel_that_could_not_be_kept_says_who_keeps_the_record() {
    let dir = tempfile::tempdir().expect("dir");
    let file = dir.path().join("panels.json");
    let _first = started(&file, "SomethingElse").await;
    std::fs::remove_file(&file).expect("the first one's panel");
    let second = started(&file, "SomethingElse").await;
    let reply = say(&second, json!("Pixoo")).await;
    assert_eq!(reply["code"], json!("internal"), "{reply}");
    let why = reply["error"].as_str().unwrap_or_default();
    assert!(why.contains("another Divoom background service"), "{why}");
}

#[tokio::test]
async fn every_model_listed_can_be_chosen_and_told_from_the_others() {
    let d = Daemon::new();
    d.panels.linked(PANEL, &json!({}), None);
    let listed = ask(&d, "panel_models", json!({})).await;
    let models = listed["models"].as_array().expect("a list");
    let mut names = std::collections::HashSet::new();
    for m in models {
        let set = say(&d, m["model"].clone()).await;
        assert_eq!(set["model"], m["model"], "{set}");
        assert_eq!(
            (&set["width"], &set["height"]),
            (&m["width"], &m["height"]),
            "{m}"
        );
        let name = m["name"].as_str().expect("a name").to_lowercase();
        assert!(names.insert(name), "listed twice: {m}");
    }
    let known = crate::panel_model::NAME_PREFIXES.iter();
    let known: std::collections::HashSet<_> = known.map(|(_, model)| json!(model)).collect();
    assert_eq!(models.len(), known.len());
    let pixoo64 = json!({"model": "Pixoo64Wifi", "name": "Pixoo64", "width": 64, "height": 64});
    assert!(models.contains(&pixoo64), "{listed}");
}
