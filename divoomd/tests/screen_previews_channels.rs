//! DV.WIDGETCLOCK: a panel on a channel it draws itself is previewed by
//! that channel, never a generic absence. Owner 2026-12-08: with the panel
//! on its clock the preview widget showed "No data".
//!
//! Through the real dispatcher onto a mock panel, one test per channel kind:
//! the clock comes back as the daemon's drawing of the time (marked
//! approximate); every other selectable channel comes back named, with no
//! pixels and a reason that names it.

use std::sync::Arc;

use base64::Engine;
use divoomd::daemon::Daemon;
use divoomd::protocol::make_request;
use divoomd::socket_server::Handler;
use serde_json::{json, Value};

const MAC: &str = "CHANNEL_A";

async fn ask(d: &Daemon, command: &str, args: Value) -> Value {
    d.handle(make_request(command, Some(args), None)).await
}

async fn linked() -> Arc<Daemon> {
    linked_as("Ditoo-Pro").await
}

async fn linked_as(name: &str) -> Arc<Daemon> {
    let d = Arc::new(Daemon::new());
    d.initialize_self_weak(Arc::downgrade(&d));
    let reply = ask(
        &d,
        "connect",
        json!({ "mock": true, "mac": MAC, "name": name }),
    )
    .await;
    assert_eq!(reply["success"], json!(true), "{reply}");
    d
}

async fn call(d: &Daemon, method: &str, args: Value) {
    let reply = ask(
        d,
        "device_call",
        json!({ "mac": MAC, "method": method, "args": args }),
    )
    .await;
    assert_eq!(reply["success"], json!(true), "{method}: {reply}");
}

async fn entry(d: &Daemon) -> Value {
    let reply = ask(d, "screen_previews", json!({ "mac": MAC })).await;
    assert_eq!(reply["success"], json!(true), "{reply}");
    reply["devices"][0].clone()
}

/// The PNG's size and how many of its pixels are lit.
fn lit(data_url: &str) -> (u32, u32, usize) {
    let b64 = data_url
        .strip_prefix("data:image/png;base64,")
        .expect("a PNG data URL");
    let png = base64::engine::general_purpose::STANDARD
        .decode(b64)
        .expect("base64");
    let img = image::load_from_memory(&png).expect("a PNG").to_rgb8();
    let lit = img.pixels().filter(|p| p.0 != [0, 0, 0]).count();
    (img.width(), img.height(), lit)
}

fn assert_clock(got: &Value) {
    assert_eq!(got["state"], json!("device_rendered"), "{got}");
    assert!(
        got["frame"].is_null(),
        "the panel's own frame is not claimed: {got}"
    );
    assert_eq!(got["channel"], json!("clock"), "{got}");
    assert_eq!(got["channel_name"], json!("Clock"), "{got}");
    let r = &got["rendering"];
    assert_eq!(r["of"], json!("clock"), "{got}");
    assert_eq!(r["approximate"], json!(true), "{got}");
    let before = jiff::ZonedDateTime::now();
    let time = r["time"].as_str().expect("the time drawn");
    let now = before.strftime("%H:%M").to_string();
    let minute_ago = before
        .checked_sub(jiff::SignedDuration::from_secs(60))
        .expect("a minute ago")
        .strftime("%H:%M")
        .to_string();
    assert!(time == now || time == minute_ago, "{time} vs {now}");
    let (w, h, ink) = lit(r["data_url"].as_str().expect("data_url"));
    assert_eq!((w, h), (16, 16), "the panel's size: {got}");
    assert!(ink > 10, "the drawing has the time in it: {ink} lit pixels");
    assert!(
        got["reason"].as_str().unwrap_or_default().contains("Clock"),
        "{got}"
    );
}

#[tokio::test]
async fn the_clock_channel_is_previewed_as_the_time() {
    let d = linked().await;
    call(&d, "switch_channel", json!(["clock"])).await;
    assert_clock(&entry(&d).await);
    call(&d, "show_clock", json!([])).await;
    let got = entry(&d).await;
    assert_clock(&got);
    assert_eq!(got["source"], json!("show_clock"));
}

/// DV.PANELREGISTRY: it was drawn at 16, whatever the panel was.
#[tokio::test]
async fn the_clock_of_a_panel_of_unknown_size_is_not_drawn() {
    let d = linked_as("SomethingElse").await;
    call(&d, "switch_channel", json!(["clock"])).await;
    let got = entry(&d).await;
    assert_eq!(got["channel"], json!("clock"), "{got}");
    assert!(got["width"].is_null(), "{got}");
    assert!(got["rendering"].is_null(), "{got}");
}

#[tokio::test]
async fn every_other_selectable_channel_is_named_without_pixels() {
    let d = linked().await;
    // The GUI's channel cards (channels_core.js) and the named switch_channel set.
    let cases = [
        ("vj", "vj", "VJ effects"),
        ("visualizer", "visualizer", "Visualizer"),
        ("eq", "visualizer", "Visualizer"),
        ("design", "design", "Design"),
        ("scoreboard", "scoreboard", "Scoreboard"),
        ("cloud", "cloud", "Cloud channel"),
        ("lighting", "lighting", "Ambient light"),
    ];
    for (asked, id, name) in cases {
        call(&d, "switch_channel", json!([asked])).await;
        let got = entry(&d).await;
        assert_eq!(got["state"], json!("device_rendered"), "{asked}: {got}");
        assert_eq!(got["channel"], json!(id), "{asked}: {got}");
        assert_eq!(got["channel_name"], json!(name), "{asked}: {got}");
        assert!(
            got["rendering"].is_null(),
            "{asked}: no drawing claimed: {got}"
        );
        assert!(got["frame"].is_null(), "{asked}: {got}");
        let why = got["reason"].as_str().unwrap_or_default();
        assert!(
            why.contains(name),
            "{asked}: the reason names the channel: {why}"
        );
    }
}

#[tokio::test]
async fn a_panel_with_no_channel_write_names_none() {
    let d = linked().await;
    let got = entry(&d).await;
    assert_eq!(got["state"], json!("nothing_sent"), "{got}");
    assert!(
        got["channel"].is_null() && got["rendering"].is_null(),
        "{got}"
    );
}
